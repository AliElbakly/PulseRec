#define INITGUID
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <functiondiscoverykeys_devpkey.h>
#include <propvarutil.h>
#include <ksmedia.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

static std::string wide_to_utf8(const std::wstring& w) {
    if (w.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    std::string out(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), (int)w.size(), &out[0], size, nullptr, nullptr);
    return out;
}

static std::wstring utf8_to_wide(const std::string& s) {
    if (s.empty()) return {};
    int size = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    std::wstring out(size, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &out[0], size);
    return out;
}

static std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '\"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out += (char)c;
                }
        }
    }
    return out;
}

struct DeviceInfo {
    std::string id;
    std::string name;
    bool is_default = false;
};

static std::vector<DeviceInfo> enumerate_devices(IMMDeviceEnumerator* enumerator, EDataFlow flow) {
    std::vector<DeviceInfo> result;

    std::wstring default_id;
    IMMDevice* def_dev = nullptr;
    if (SUCCEEDED(enumerator->GetDefaultAudioEndpoint(flow, eConsole, &def_dev)) && def_dev) {
        LPWSTR id_str = nullptr;
        if (SUCCEEDED(def_dev->GetId(&id_str)) && id_str) {
            default_id = id_str;
            CoTaskMemFree(id_str);
        }
        def_dev->Release();
    }

    IMMDeviceCollection* collection = nullptr;
    if (FAILED(enumerator->EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, &collection)) || !collection) {
        return result;
    }

    UINT count = 0;
    collection->GetCount(&count);
    for (UINT i = 0; i < count; ++i) {
        IMMDevice* dev = nullptr;
        if (FAILED(collection->Item(i, &dev)) || !dev) continue;

        DeviceInfo info;
        LPWSTR id_str = nullptr;
        if (SUCCEEDED(dev->GetId(&id_str)) && id_str) {
            std::wstring wid(id_str);
            info.id = wide_to_utf8(wid);
            info.is_default = (!default_id.empty() && wid == default_id);
            CoTaskMemFree(id_str);
        }

        IPropertyStore* props = nullptr;
        if (SUCCEEDED(dev->OpenPropertyStore(STGM_READ, &props)) && props) {
            PROPVARIANT var_name;
            PropVariantInit(&var_name);
            if (SUCCEEDED(props->GetValue(PKEY_Device_FriendlyName, &var_name)) && var_name.vt == VT_LPWSTR && var_name.pwszVal) {
                info.name = wide_to_utf8(var_name.pwszVal);
            }
            PropVariantClear(&var_name);
            props->Release();
        }
        if (info.name.empty()) {
            info.name = (flow == eRender) ? "System Output" : "Microphone";
        }

        result.push_back(std::move(info));
        dev->Release();
    }
    collection->Release();
    return result;
}

static int cmd_list() {
    IMMDeviceEnumerator* enumerator = nullptr;
    HRESULT hr = CoCreateInstance(
        CLSID_MMDeviceEnumerator, nullptr, CLSCTX_ALL,
        IID_IMMDeviceEnumerator, (void**)&enumerator
    );
    if (FAILED(hr) || !enumerator) {
        std::cout << "{\"render\":[],\"capture\":[],\"error\":\"CoCreateInstance failed\"}\n";
        return 1;
    }

    auto render = enumerate_devices(enumerator, eRender);
    auto capture = enumerate_devices(enumerator, eCapture);
    enumerator->Release();

    std::cout << "{\"render\":[";
    for (size_t i = 0; i < render.size(); ++i) {
        if (i) std::cout << ",";
        std::cout << "{\"id\":\"" << json_escape(render[i].id)
                  << "\",\"name\":\"" << json_escape(render[i].name)
                  << "\",\"default\":" << (render[i].is_default ? "true" : "false") << "}";
    }
    std::cout << "],\"capture\":[";
    for (size_t i = 0; i < capture.size(); ++i) {
        if (i) std::cout << ",";
        std::cout << "{\"id\":\"" << json_escape(capture[i].id)
                  << "\",\"name\":\"" << json_escape(capture[i].name)
                  << "\",\"default\":" << (capture[i].is_default ? "true" : "false") << "}";
    }
    std::cout << "]}\n";
    return 0;
}

#pragma pack(push, 1)
struct WavHeader {
    char riff[4] = {'R','I','F','F'};
    uint32_t chunk_size = 36;
    char wave[4] = {'W','A','V','E'};
    char fmt[4] = {'f','m','t',' '};
    uint32_t fmt_size = 16;
    uint16_t audio_format = 1; // PCM
    uint16_t num_channels = 2;
    uint32_t sample_rate = 48000;
    uint32_t byte_rate = 192000;
    uint16_t block_align = 4;
    uint16_t bits_per_sample = 16;
    char data[4] = {'d','a','t','a'};
    uint32_t data_size = 0;
};
#pragma pack(pop)

static bool is_ieee_float(const WAVEFORMATEX* fmt) {
    if (fmt->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) return true;
    if (fmt->wFormatTag == WAVE_FORMAT_EXTENSIBLE && fmt->cbSize >= 22) {
        const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(fmt);
        return IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) != 0;
    }
    return false;
}

static inline int16_t float_to_i16(float v) {
    if (v > 1.0f) v = 1.0f;
    if (v < -1.0f) v = -1.0f;
    return static_cast<int16_t>(v * 32767.0f);
}

static int cmd_record(const std::string& mode, const std::string& out_path, const std::string& device_id, bool emit_meter) {
    bool is_loopback = (mode == "loopback");
    EDataFlow flow = is_loopback ? eRender : eCapture;

    IMMDeviceEnumerator* enumerator = nullptr;
    HRESULT hr = CoCreateInstance(
        CLSID_MMDeviceEnumerator, nullptr, CLSCTX_ALL,
        IID_IMMDeviceEnumerator, (void**)&enumerator
    );
    if (FAILED(hr) || !enumerator) {
        std::cerr << "{\"error\":\"Failed to create MMDeviceEnumerator\"}\n";
        return 1;
    }

    IMMDevice* device = nullptr;
    if (!device_id.empty()) {
        std::wstring wid = utf8_to_wide(device_id);
        hr = enumerator->GetDevice(wid.c_str(), &device);
    } else {
        hr = enumerator->GetDefaultAudioEndpoint(flow, eConsole, &device);
    }
    enumerator->Release();

    if (FAILED(hr) || !device) {
        std::cerr << "{\"error\":\"Failed to open audio endpoint\"}\n";
        return 2;
    }

    IAudioClient* audio_client = nullptr;
    hr = device->Activate(IID_IAudioClient, CLSCTX_ALL, nullptr, (void**)&audio_client);
    device->Release();
    if (FAILED(hr) || !audio_client) {
        std::cerr << "{\"error\":\"Failed to activate IAudioClient\"}\n";
        return 3;
    }

    WAVEFORMATEX* mix_fmt = nullptr;
    hr = audio_client->GetMixFormat(&mix_fmt);
    if (FAILED(hr) || !mix_fmt) {
        audio_client->Release();
        std::cerr << "{\"error\":\"Failed to get mix format\"}\n";
        return 4;
    }

    const uint32_t sample_rate = mix_fmt->nSamplesPerSec;
    const uint16_t in_channels = mix_fmt->nChannels;
    const uint16_t out_channels = (in_channels >= 2) ? 2 : 1;
    const bool float_input = is_ieee_float(mix_fmt);
    const uint16_t in_bits = mix_fmt->wBitsPerSample;

    REFERENCE_TIME buffer_duration = 10000000; // 1 second
    DWORD stream_flags = is_loopback ? AUDCLNT_STREAMFLAGS_LOOPBACK : 0;
    hr = audio_client->Initialize(
        AUDCLNT_SHAREMODE_SHARED,
        stream_flags,
        buffer_duration,
        0,
        mix_fmt,
        nullptr
    );
    CoTaskMemFree(mix_fmt);

    if (FAILED(hr)) {
        audio_client->Release();
        std::cerr << "{\"error\":\"Failed to initialize IAudioClient\",\"hr\":" << (unsigned long)hr << "}\n";
        return 5;
    }

    IAudioCaptureClient* capture_client = nullptr;
    hr = audio_client->GetService(IID_IAudioCaptureClient, (void**)&capture_client);
    if (FAILED(hr) || !capture_client) {
        audio_client->Release();
        std::cerr << "{\"error\":\"Failed to get IAudioCaptureClient\"}\n";
        return 6;
    }

    std::ofstream wav_file;
    bool writing_file = !out_path.empty();
    if (writing_file) {
        std::wstring wout = utf8_to_wide(out_path);
        wav_file.open(out_path, std::ios::binary | std::ios::trunc);
        if (!wav_file.is_open()) {
            capture_client->Release();
            audio_client->Release();
            std::cerr << "{\"error\":\"Failed to open output WAV file\"}\n";
            return 7;
        }
        WavHeader hdr;
        hdr.num_channels = out_channels;
        hdr.sample_rate = sample_rate;
        hdr.bits_per_sample = 16;
        hdr.block_align = out_channels * 2;
        hdr.byte_rate = sample_rate * hdr.block_align;
        hdr.data_size = 0;
        hdr.chunk_size = 36;
        wav_file.write(reinterpret_cast<const char*>(&hdr), sizeof(hdr));
    }

    hr = audio_client->Start();
    if (FAILED(hr)) {
        capture_client->Release();
        audio_client->Release();
        std::cerr << "{\"error\":\"Failed to start IAudioClient\"}\n";
        return 8;
    }

    std::atomic<bool> running{true};
    std::atomic<bool> paused{false};

    // Control thread listening on stdin for STOP / PAUSE / RESUME or EOF
    std::thread ctrl_thread([&]() {
        std::string line;
        while (std::getline(std::cin, line)) {
            while (!line.empty() && (line.back() == '\r' || line.back() == '\n' || line.back() == ' ')) {
                line.pop_back();
            }
            if (line == "STOP" || line == "QUIT") {
                running.store(false);
                break;
            } else if (line == "PAUSE") {
                paused.store(true);
            } else if (line == "RESUME") {
                paused.store(false);
            }
        }
        running.store(false);
    });

    std::vector<int16_t> pcm_buf;
    std::vector<int16_t> silence_buf;
    uint64_t total_frames_written = 0;
    double active_seconds = 0.0;
    auto last_tick = std::chrono::steady_clock::now();
    auto last_meter = last_tick;
    double meter_sum_sq = 0.0;
    uint64_t meter_samples = 0;

    std::cerr << "{\"ready\":true,\"sr\":" << sample_rate << ",\"ch\":" << out_channels << "}\n";
    std::cerr.flush();

    while (running.load()) {
        Sleep(10);
        auto now = std::chrono::steady_clock::now();
        double dt = std::chrono::duration<double>(now - last_tick).count();
        last_tick = now;

        bool is_paused = paused.load();
        if (!is_paused) {
            active_seconds += dt;
        }

        UINT32 packet_frames = 0;
        while (SUCCEEDED(capture_client->GetNextPacketSize(&packet_frames)) && packet_frames > 0) {
            BYTE* data = nullptr;
            UINT32 num_frames = 0;
            DWORD flags = 0;
            hr = capture_client->GetBuffer(&data, &num_frames, &flags, nullptr, nullptr);
            if (FAILED(hr)) break;

            pcm_buf.resize(num_frames * out_channels);
            bool silent = (flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0 || data == nullptr;

            if (silent) {
                std::fill(pcm_buf.begin(), pcm_buf.end(), 0);
            } else if (float_input && in_bits == 32) {
                const float* fdata = reinterpret_cast<const float*>(data);
                for (UINT32 f = 0; f < num_frames; ++f) {
                    if (out_channels == 2) {
                        float l = fdata[f * in_channels + 0];
                        float r = (in_channels > 1) ? fdata[f * in_channels + 1] : l;
                        pcm_buf[f * 2 + 0] = float_to_i16(l);
                        pcm_buf[f * 2 + 1] = float_to_i16(r);
                        meter_sum_sq += (double)l * l + (double)r * r;
                        meter_samples += 2;
                    } else {
                        float m = fdata[f * in_channels];
                        pcm_buf[f] = float_to_i16(m);
                        meter_sum_sq += (double)m * m;
                        meter_samples += 1;
                    }
                }
            } else if (!float_input && in_bits == 16) {
                const int16_t* idata = reinterpret_cast<const int16_t*>(data);
                for (UINT32 f = 0; f < num_frames; ++f) {
                    if (out_channels == 2) {
                        int16_t l = idata[f * in_channels + 0];
                        int16_t r = (in_channels > 1) ? idata[f * in_channels + 1] : l;
                        pcm_buf[f * 2 + 0] = l;
                        pcm_buf[f * 2 + 1] = r;
                        double fl = l / 32768.0, fr = r / 32768.0;
                        meter_sum_sq += fl * fl + fr * fr;
                        meter_samples += 2;
                    } else {
                        int16_t m = idata[f * in_channels];
                        pcm_buf[f] = m;
                        double fm = m / 32768.0;
                        meter_sum_sq += fm * fm;
                        meter_samples += 1;
                    }
                }
            } else {
                std::fill(pcm_buf.begin(), pcm_buf.end(), 0);
            }

            capture_client->ReleaseBuffer(num_frames);

            if (writing_file && !is_paused && num_frames > 0) {
                wav_file.write(reinterpret_cast<const char*>(pcm_buf.data()), pcm_buf.size() * sizeof(int16_t));
                total_frames_written += num_frames;
            }
        }

        // Pad silence for loopback when no audio is playing so WAV stays in sync with video
        if (writing_file && !is_paused) {
            uint64_t expected_frames = static_cast<uint64_t>(active_seconds * sample_rate);
            if (expected_frames > total_frames_written + (sample_rate / 40)) { // >25ms behind
                uint64_t missing = expected_frames - total_frames_written;
                if (missing > sample_rate) missing = sample_rate; // cap chunk
                silence_buf.assign(missing * out_channels, 0);
                wav_file.write(reinterpret_cast<const char*>(silence_buf.data()), silence_buf.size() * sizeof(int16_t));
                total_frames_written += missing;
            }
        }

        if (emit_meter && std::chrono::duration<double>(now - last_meter).count() >= 0.08) {
            last_meter = now;
            double rms = (meter_samples > 0) ? std::sqrt(meter_sum_sq / (double)meter_samples) : 0.0;
            double db = (rms > 1e-6) ? (20.0 * std::log10(rms)) : -90.0;
            char buf[128];
            std::snprintf(buf, sizeof(buf), "{\"rms\":%.4f,\"db\":%.1f,\"sr\":%u,\"ch\":%u}\n", rms, db, sample_rate, out_channels);
            std::cerr << buf;
            std::cerr.flush();
            meter_sum_sq = 0.0;
            meter_samples = 0;
        }
    }

    audio_client->Stop();
    capture_client->Release();
    audio_client->Release();

    if (writing_file && wav_file.is_open()) {
        uint64_t data_bytes_64 = total_frames_written * out_channels * sizeof(int16_t);
        uint32_t data_bytes = (data_bytes_64 > 0xFFFFFFFFULL - 36ULL) ? (uint32_t)(0xFFFFFFFFULL - 36ULL) : (uint32_t)data_bytes_64;
        WavHeader hdr;
        hdr.num_channels = out_channels;
        hdr.sample_rate = sample_rate;
        hdr.bits_per_sample = 16;
        hdr.block_align = out_channels * 2;
        hdr.byte_rate = sample_rate * hdr.block_align;
        hdr.data_size = data_bytes;
        hdr.chunk_size = 36 + data_bytes;
        wav_file.seekp(0, std::ios::beg);
        wav_file.write(reinterpret_cast<const char*>(&hdr), sizeof(hdr));
        wav_file.flush();
        wav_file.close();
    }

    if (ctrl_thread.joinable()) {
        ctrl_thread.detach();
    }
    return 0;
}

int main(int argc, char** argv) {
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);

    std::string mode = "loopback";
    std::string out_path;
    std::string device_id;
    bool do_list = false;
    bool do_record = false;
    bool emit_meter = false;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--list") {
            do_list = true;
        } else if (arg == "--record") {
            do_record = true;
        } else if (arg == "--meter") {
            emit_meter = true;
        } else if (arg == "--mode" && i + 1 < argc) {
            mode = argv[++i];
        } else if (arg == "--out" && i + 1 < argc) {
            out_path = argv[++i];
        } else if (arg == "--device" && i + 1 < argc) {
            device_id = argv[++i];
        }
    }

    int rc = 0;
    if (do_list) {
        rc = cmd_list();
    } else if (do_record) {
        rc = cmd_record(mode, out_path, device_id, emit_meter);
    } else {
        std::cerr << "Usage: wasapi_capture.exe --list | --record --mode loopback|mic [--out file.wav] [--device id] [--meter]\n";
        rc = 1;
    }

    CoUninitialize();
    return rc;
}
