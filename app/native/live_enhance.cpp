#define INITGUID
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmsystem.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <ksmedia.h>

extern "C" {
#include "rnnoise/include/rnnoise.h"
}

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <iostream>
#include <string>
#include <thread>
#include <vector>

static constexpr double PI = 3.14159265358979323846;
static constexpr UINT32 RNN_FRAME = 480; // 10 ms at 48 kHz

static std::wstring utf8_to_wide(const std::string& s) {
    if (s.empty()) return {};
    int size = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    std::wstring out(size, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &out[0], size);
    return out;
}

static bool is_ieee_float(const WAVEFORMATEX* fmt) {
    if (fmt->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) return true;
    if (fmt->wFormatTag == WAVE_FORMAT_EXTENSIBLE && fmt->cbSize >= 22) {
        const auto* ext = reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(fmt);
        return IsEqualGUID(ext->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) != 0;
    }
    return false;
}

struct Biquad {
    double b0 = 1.0, b1 = 0.0, b2 = 0.0;
    double a1 = 0.0, a2 = 0.0;
    double z1 = 0.0, z2 = 0.0;

    void set_highpass(double sr, double freq, double q = 0.7071) {
        double w0 = 2.0 * PI * freq / sr;
        double cw = std::cos(w0), sw = std::sin(w0);
        double alpha = sw / (2.0 * q);
        double a0 = 1.0 + alpha;
        b0 = ((1.0 + cw) * 0.5) / a0;
        b1 = (-(1.0 + cw)) / a0;
        b2 = ((1.0 + cw) * 0.5) / a0;
        a1 = (-2.0 * cw) / a0;
        a2 = (1.0 - alpha) / a0;
    }

    void set_peaking(double sr, double freq, double q, double gain_db) {
        double A = std::pow(10.0, gain_db / 40.0);
        double w0 = 2.0 * PI * freq / sr;
        double cw = std::cos(w0), sw = std::sin(w0);
        double alpha = sw / (2.0 * q);
        double a0 = 1.0 + alpha / A;
        b0 = (1.0 + alpha * A) / a0;
        b1 = (-2.0 * cw) / a0;
        b2 = (1.0 - alpha * A) / a0;
        a1 = (-2.0 * cw) / a0;
        a2 = (1.0 - alpha / A) / a0;
    }

    inline float process(float x) {
        double out = b0 * x + z1;
        z1 = b1 * x - a1 * out + z2;
        z2 = b2 * x - a2 * out;
        return static_cast<float>(out);
    }
};

struct NeuralVoiceChain {
    DenoiseState* rnn_l = nullptr;
    DenoiseState* rnn_r = nullptr;
    Biquad hpf[2];
    Biquad demud[2];
    Biquad presence[2];

    float wet_mix = 1.0f;
    double target_rms = 0.14;
    double max_gain = 2.0;
    double agc_env = 0.08;
    double agc_gain = 1.0;

    void init(const std::string& strength) {
        rnn_l = rnnoise_create(nullptr);
        rnn_r = rnnoise_create(nullptr);

        double hp_freq = 80.0;
        double dm_db = -1.5;
        double pr_db = 3.0;
        if (strength == "light") {
            wet_mix = 0.70f;
            hp_freq = 70.0;
            dm_db = -0.8;
            pr_db = 1.8;
            target_rms = 0.12;
            max_gain = 1.5;
        } else if (strength == "strong") {
            wet_mix = 1.0f;
            hp_freq = 95.0;
            dm_db = -2.5;
            pr_db = 4.2;
            target_rms = 0.16;
            max_gain = 2.4;
        } else {
            wet_mix = 0.92f;
            hp_freq = 80.0;
            dm_db = -1.5;
            pr_db = 3.0;
            target_rms = 0.14;
            max_gain = 2.0;
        }

        for (int c = 0; c < 2; ++c) {
            hpf[c].set_highpass(48000.0, hp_freq, 0.7071);
            demud[c].set_peaking(48000.0, 260.0, 1.0, dm_db);
            presence[c].set_peaking(48000.0, 3000.0, 1.1, pr_db);
        }
    }

    ~NeuralVoiceChain() {
        if (rnn_l) rnnoise_destroy(rnn_l);
        if (rnn_r) rnnoise_destroy(rnn_r);
    }

    // Processes an exact 480-sample stereo frame at 48 kHz in-place.
    // Returns estimated noise reduction in dB.
    double process_480(float* l_buf, float* r_buf, bool bypass) {
        if (bypass) return 0.0;

        float dry_l[RNN_FRAME], dry_r[RNN_FRAME];
        float rnn_in_l[RNN_FRAME], rnn_in_r[RNN_FRAME];
        double in_energy = 0.0;

        for (UINT32 i = 0; i < RNN_FRAME; ++i) {
            dry_l[i] = l_buf[i];
            dry_r[i] = r_buf[i];
            in_energy += (double)l_buf[i] * l_buf[i] + (double)r_buf[i] * r_buf[i];
            // RNNoise operates on 16-bit PCM scale floats [-32768, 32767]
            rnn_in_l[i] = std::clamp(l_buf[i], -1.0f, 1.0f) * 32767.0f;
            rnn_in_r[i] = std::clamp(r_buf[i], -1.0f, 1.0f) * 32767.0f;
        }

        float vad_l = rnn_l ? rnnoise_process_frame(rnn_l, rnn_in_l, rnn_in_l) : 1.0f;
        float vad_r = rnn_r ? rnnoise_process_frame(rnn_r, rnn_in_r, rnn_in_r) : 1.0f;
        float vad = std::max(vad_l, vad_r);

        double clean_energy = 0.0;
        for (UINT32 i = 0; i < RNN_FRAME; ++i) {
            float cl = rnn_in_l[i] / 32767.0f;
            float cr = rnn_in_r[i] / 32767.0f;

            // Blend wet/dry smoothly
            float ml = cl * wet_mix + dry_l[i] * (1.0f - wet_mix);
            float mr = cr * wet_mix + dry_r[i] * (1.0f - wet_mix);

            // Clean speech clarity EQ
            ml = presence[0].process(demud[0].process(hpf[0].process(ml)));
            mr = presence[1].process(demud[1].process(hpf[1].process(mr)));

            clean_energy += (double)ml * ml + (double)mr * mr;

            // Smooth speech-only auto-gain (only adjusts during detected voice, never amplifies silence)
            double mag = 0.5 * (std::fabs(ml) + std::fabs(mr));
            if (vad > 0.35f && mag > 0.008) {
                agc_env = 0.9992 * agc_env + 0.0008 * mag;
            }
            double desired = std::clamp(target_rms / std::max(agc_env, 0.02), 0.85, max_gain);
            agc_gain = 0.997 * agc_gain + 0.003 * desired;

            l_buf[i] = std::tanh(static_cast<float>(ml * agc_gain));
            r_buf[i] = std::tanh(static_cast<float>(mr * agc_gain));
        }

        double in_rms = std::sqrt(in_energy / (2.0 * RNN_FRAME));
        double out_rms = std::sqrt(clean_energy / (2.0 * RNN_FRAME));
        if (in_rms > 1e-5 && out_rms < in_rms) {
            return std::clamp(20.0 * std::log10(in_rms / std::max(out_rms, 1e-6)), 0.0, 35.0);
        }
        return 0.0;
    }
};

static int run_live(
    const std::string& mode,
    const std::string& in_device_id,
    const std::string& out_device_id,
    const std::string& strength
) {
    // Request 1 ms Windows timer resolution for glitch-free audio streaming
    timeBeginPeriod(1);

    bool is_loopback = (mode == "loopback");
    EDataFlow in_flow = is_loopback ? eRender : eCapture;

    IMMDeviceEnumerator* enumerator = nullptr;
    HRESULT hr = CoCreateInstance(
        CLSID_MMDeviceEnumerator, nullptr, CLSCTX_ALL,
        IID_IMMDeviceEnumerator, (void**)&enumerator
    );
    if (FAILED(hr) || !enumerator) {
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to create MMDeviceEnumerator\"}\n";
        return 1;
    }

    IMMDevice* in_dev = nullptr;
    if (!in_device_id.empty()) {
        std::wstring wid = utf8_to_wide(in_device_id);
        hr = enumerator->GetDevice(wid.c_str(), &in_dev);
    } else {
        hr = enumerator->GetDefaultAudioEndpoint(in_flow, eConsole, &in_dev);
    }
    if (FAILED(hr) || !in_dev) {
        enumerator->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to open input audio device\"}\n";
        return 2;
    }

    IMMDevice* out_dev = nullptr;
    if (!out_device_id.empty()) {
        std::wstring wid = utf8_to_wide(out_device_id);
        hr = enumerator->GetDevice(wid.c_str(), &out_dev);
    } else {
        hr = enumerator->GetDefaultAudioEndpoint(eRender, eConsole, &out_dev);
    }
    enumerator->Release();
    if (FAILED(hr) || !out_dev) {
        in_dev->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to open output headset device\"}\n";
        return 3;
    }

    if (is_loopback) {
        LPWSTR id1 = nullptr, id2 = nullptr;
        in_dev->GetId(&id1);
        out_dev->GetId(&id2);
        bool same = (id1 && id2 && wcscmp(id1, id2) == 0);
        if (id1) CoTaskMemFree(id1);
        if (id2) CoTaskMemFree(id2);
        if (same) {
            in_dev->Release();
            out_dev->Release();
            timeEndPeriod(1);
            std::cerr << "{\"error\":\"Select a different Output Headset than the Video Input Source to avoid echo feedback.\"}\n";
            return 4;
        }
    }

    IAudioClient* cap_audio = nullptr;
    IAudioClient* ren_audio = nullptr;
    hr = in_dev->Activate(IID_IAudioClient, CLSCTX_ALL, nullptr, (void**)&cap_audio);
    in_dev->Release();
    if (FAILED(hr) || !cap_audio) {
        out_dev->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to activate capture IAudioClient\"}\n";
        return 5;
    }

    hr = out_dev->Activate(IID_IAudioClient, CLSCTX_ALL, nullptr, (void**)&ren_audio);
    out_dev->Release();
    if (FAILED(hr) || !ren_audio) {
        cap_audio->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to activate render IAudioClient\"}\n";
        return 6;
    }

    WAVEFORMATEX* in_fmt = nullptr;
    WAVEFORMATEX* out_fmt = nullptr;
    cap_audio->GetMixFormat(&in_fmt);
    ren_audio->GetMixFormat(&out_fmt);
    if (!in_fmt || !out_fmt) {
        if (in_fmt) CoTaskMemFree(in_fmt);
        if (out_fmt) CoTaskMemFree(out_fmt);
        cap_audio->Release();
        ren_audio->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to query device mix formats\"}\n";
        return 7;
    }

    const uint32_t in_sr = in_fmt->nSamplesPerSec;
    const uint16_t in_ch = in_fmt->nChannels;
    const bool in_float = is_ieee_float(in_fmt);
    const uint16_t in_bits = in_fmt->wBitsPerSample;

    const uint32_t out_sr = out_fmt->nSamplesPerSec;
    const uint16_t out_ch = out_fmt->nChannels;
    const bool out_float = is_ieee_float(out_fmt);
    const uint16_t out_bits = out_fmt->wBitsPerSample;

    // 120 ms buffers to eliminate audio underruns/cuts completely
    REFERENCE_TIME buf_duration = 1200000;
    DWORD cap_flags = is_loopback ? AUDCLNT_STREAMFLAGS_LOOPBACK : 0;
    hr = cap_audio->Initialize(AUDCLNT_SHAREMODE_SHARED, cap_flags, buf_duration, 0, in_fmt, nullptr);
    CoTaskMemFree(in_fmt);
    if (FAILED(hr)) {
        CoTaskMemFree(out_fmt);
        cap_audio->Release();
        ren_audio->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to initialize input stream\"}\n";
        return 8;
    }

    hr = ren_audio->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, buf_duration, 0, out_fmt, nullptr);
    CoTaskMemFree(out_fmt);
    if (FAILED(hr)) {
        cap_audio->Release();
        ren_audio->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to initialize headset output stream\"}\n";
        return 9;
    }

    IAudioCaptureClient* cap_client = nullptr;
    IAudioRenderClient* ren_client = nullptr;
    cap_audio->GetService(IID_IAudioCaptureClient, (void**)&cap_client);
    ren_audio->GetService(IID_IAudioRenderClient, (void**)&ren_client);
    if (!cap_client || !ren_client) {
        if (cap_client) cap_client->Release();
        if (ren_client) ren_client->Release();
        cap_audio->Release();
        ren_audio->Release();
        timeEndPeriod(1);
        std::cerr << "{\"error\":\"Failed to acquire capture/render clients\"}\n";
        return 10;
    }

    UINT32 ren_buf_frames = 0;
    ren_audio->GetBufferSize(&ren_buf_frames);

    // Pre-fill 30 ms of silence into render buffer to prevent initial stutter/underrun
    UINT32 prefill = std::min<UINT32>(ren_buf_frames / 3, (out_sr * 30) / 1000);
    if (prefill > 0) {
        BYTE* pre_buf = nullptr;
        if (SUCCEEDED(ren_client->GetBuffer(prefill, &pre_buf)) && pre_buf) {
            ren_client->ReleaseBuffer(prefill, AUDCLNT_BUFFERFLAGS_SILENT);
        }
    }

    NeuralVoiceChain dsp;
    dsp.init(strength);

    // Raise thread priority for smooth real-time audio
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);

    cap_audio->Start();
    ren_audio->Start();

    std::atomic<bool> running{true};
    std::atomic<bool> bypass{false};

    std::thread ctrl_thread([&]() {
        std::string line;
        while (std::getline(std::cin, line)) {
            while (!line.empty() && (line.back() == '\r' || line.back() == '\n' || line.back() == ' ')) {
                line.pop_back();
            }
            if (line == "STOP" || line == "QUIT") {
                running.store(false);
                break;
            } else if (line == "BYPASS 1") {
                bypass.store(true);
            } else if (line == "BYPASS 0") {
                bypass.store(false);
            }
        }
        running.store(false);
    });

    std::cerr << "{\"connected\":true,\"engine\":\"rnnoise\",\"in_sr\":" << in_sr << ",\"out_sr\":" << out_sr << "}\n";
    std::cerr.flush();

    std::deque<float> fifo_in_l, fifo_in_r;
    std::deque<float> fifo_out_l, fifo_out_r;
    std::vector<float> tmp_l, tmp_r;

    auto last_meter = std::chrono::steady_clock::now();
    double in_sq = 0.0, out_sq = 0.0, nr_sum = 0.0;
    uint64_t meter_n = 0, nr_frames = 0;

    while (running.load()) {
        Sleep(2);

        // 1. Drain all available capture packets into 48 kHz input FIFO
        UINT32 pkt_frames = 0;
        while (SUCCEEDED(cap_client->GetNextPacketSize(&pkt_frames)) && pkt_frames > 0) {
            BYTE* data = nullptr;
            UINT32 num_frames = 0;
            DWORD flags = 0;
            if (FAILED(cap_client->GetBuffer(&data, &num_frames, &flags, nullptr, nullptr))) break;

            tmp_l.resize(num_frames);
            tmp_r.resize(num_frames);
            bool silent = (flags & AUDCLNT_BUFFERFLAGS_SILENT) != 0 || data == nullptr;
            if (silent) {
                std::fill(tmp_l.begin(), tmp_l.end(), 0.0f);
                std::fill(tmp_r.begin(), tmp_r.end(), 0.0f);
            } else if (in_float && in_bits == 32) {
                const float* f = reinterpret_cast<const float*>(data);
                for (UINT32 i = 0; i < num_frames; ++i) {
                    tmp_l[i] = f[i * in_ch];
                    tmp_r[i] = (in_ch > 1) ? f[i * in_ch + 1] : tmp_l[i];
                }
            } else if (!in_float && in_bits == 16) {
                const int16_t* s = reinterpret_cast<const int16_t*>(data);
                for (UINT32 i = 0; i < num_frames; ++i) {
                    tmp_l[i] = s[i * in_ch] / 32768.0f;
                    tmp_r[i] = (in_ch > 1) ? (s[i * in_ch + 1] / 32768.0f) : tmp_l[i];
                }
            } else {
                std::fill(tmp_l.begin(), tmp_l.end(), 0.0f);
                std::fill(tmp_r.begin(), tmp_r.end(), 0.0f);
            }
            cap_client->ReleaseBuffer(num_frames);

            // Resample to 48 kHz if input sample rate differs
            if (in_sr == 48000 || num_frames <= 1) {
                for (UINT32 i = 0; i < num_frames; ++i) {
                    fifo_in_l.push_back(tmp_l[i]);
                    fifo_in_r.push_back(tmp_r[i]);
                }
            } else {
                UINT32 n48 = std::max<UINT32>(1, (UINT32)((uint64_t)num_frames * 48000 / in_sr));
                double ratio = (double)(num_frames - 1) / (double)std::max<UINT32>(1, n48 - 1);
                for (UINT32 i = 0; i < n48; ++i) {
                    double pos = i * ratio;
                    UINT32 idx = (UINT32)pos;
                    float frac = (float)(pos - idx);
                    UINT32 idx2 = std::min(idx + 1, num_frames - 1);
                    fifo_in_l.push_back(tmp_l[idx] * (1.0f - frac) + tmp_l[idx2] * frac);
                    fifo_in_r.push_back(tmp_r[idx] * (1.0f - frac) + tmp_r[idx2] * frac);
                }
            }
        }

        // 2. Process exact 480-sample (10 ms) RNNoise neural frames
        bool is_bypass = bypass.load();
        while (fifo_in_l.size() >= RNN_FRAME) {
            float fl[RNN_FRAME], fr[RNN_FRAME];
            for (UINT32 i = 0; i < RNN_FRAME; ++i) {
                fl[i] = fifo_in_l.front(); fifo_in_l.pop_front();
                fr[i] = fifo_in_r.front(); fifo_in_r.pop_front();
                in_sq += 0.5 * ((double)fl[i] * fl[i] + (double)fr[i] * fr[i]);
            }

            double nr = dsp.process_480(fl, fr, is_bypass);
            nr_sum += nr;
            nr_frames++;

            for (UINT32 i = 0; i < RNN_FRAME; ++i) {
                out_sq += 0.5 * ((double)fl[i] * fl[i] + (double)fr[i] * fr[i]);
            }
            meter_n += RNN_FRAME;

            // Resample from 48 kHz to out_sr if needed
            if (out_sr == 48000) {
                for (UINT32 i = 0; i < RNN_FRAME; ++i) {
                    fifo_out_l.push_back(fl[i]);
                    fifo_out_r.push_back(fr[i]);
                }
            } else {
                UINT32 n_out = std::max<UINT32>(1, (UINT32)((uint64_t)RNN_FRAME * out_sr / 48000));
                double ratio = (double)(RNN_FRAME - 1) / (double)std::max<UINT32>(1, n_out - 1);
                for (UINT32 i = 0; i < n_out; ++i) {
                    double pos = i * ratio;
                    UINT32 idx = (UINT32)pos;
                    float frac = (float)(pos - idx);
                    UINT32 idx2 = std::min(idx + 1, RNN_FRAME - 1);
                    fifo_out_l.push_back(fl[idx] * (1.0f - frac) + fl[idx2] * frac);
                    fifo_out_r.push_back(fr[idx] * (1.0f - frac) + fr[idx2] * frac);
                }
            }
        }

        // Cap output FIFO to ~100 ms max latency so drift never builds up
        UINT32 max_fifo = (out_sr * 100) / 1000;
        while (fifo_out_l.size() > max_fifo) {
            fifo_out_l.pop_front();
            fifo_out_r.pop_front();
        }

        // 3. Write smoothly to WASAPI headset output
        if (!fifo_out_l.empty()) {
            UINT32 padding = 0;
            if (SUCCEEDED(ren_audio->GetCurrentPadding(&padding))) {
                UINT32 avail = (ren_buf_frames > padding) ? (ren_buf_frames - padding) : 0;
                UINT32 to_write = std::min<UINT32>((UINT32)fifo_out_l.size(), avail);
                if (to_write > 0) {
                    BYTE* out_buf = nullptr;
                    if (SUCCEEDED(ren_client->GetBuffer(to_write, &out_buf)) && out_buf) {
                        if (out_float && out_bits == 32) {
                            float* dst = reinterpret_cast<float*>(out_buf);
                            for (UINT32 i = 0; i < to_write; ++i) {
                                float l = fifo_out_l.front(); fifo_out_l.pop_front();
                                float r = fifo_out_r.front(); fifo_out_r.pop_front();
                                if (out_ch >= 2) {
                                    dst[i * out_ch] = l;
                                    dst[i * out_ch + 1] = r;
                                    for (UINT16 c = 2; c < out_ch; ++c) dst[i * out_ch + c] = 0.0f;
                                } else {
                                    dst[i] = 0.5f * (l + r);
                                }
                            }
                        } else if (!out_float && out_bits == 16) {
                            int16_t* dst = reinterpret_cast<int16_t*>(out_buf);
                            for (UINT32 i = 0; i < to_write; ++i) {
                                int16_t l = (int16_t)(std::clamp(fifo_out_l.front(), -1.0f, 1.0f) * 32767.0f);
                                int16_t r = (int16_t)(std::clamp(fifo_out_r.front(), -1.0f, 1.0f) * 32767.0f);
                                fifo_out_l.pop_front();
                                fifo_out_r.pop_front();
                                if (out_ch >= 2) {
                                    dst[i * out_ch] = l;
                                    dst[i * out_ch + 1] = r;
                                    for (UINT16 c = 2; c < out_ch; ++c) dst[i * out_ch + c] = 0;
                                } else {
                                    dst[i] = (int16_t)(((int32_t)l + r) / 2);
                                }
                            }
                        }
                        ren_client->ReleaseBuffer(to_write, 0);
                    }
                }
            }
        }

        auto now = std::chrono::steady_clock::now();
        if (std::chrono::duration<double>(now - last_meter).count() >= 0.09) {
            last_meter = now;
            double in_rms = (meter_n > 0) ? std::sqrt(in_sq / meter_n) : 0.0;
            double out_rms = (meter_n > 0) ? std::sqrt(out_sq / meter_n) : 0.0;
            double in_db = (in_rms > 1e-6) ? (20.0 * std::log10(in_rms)) : -90.0;
            double out_db = (out_rms > 1e-6) ? (20.0 * std::log10(out_rms)) : -90.0;
            double nr_db = (nr_frames > 0) ? (nr_sum / nr_frames) : 0.0;
            char buf[160];
            std::snprintf(buf, sizeof(buf), "{\"in_db\":%.1f,\"out_db\":%.1f,\"nr_db\":%.1f}\n", in_db, out_db, nr_db);
            std::cerr << buf;
            std::cerr.flush();
            in_sq = 0.0; out_sq = 0.0; nr_sum = 0.0; meter_n = 0; nr_frames = 0;
        }
    }

    cap_audio->Stop();
    ren_audio->Stop();
    cap_client->Release();
    ren_client->Release();
    cap_audio->Release();
    ren_audio->Release();
    timeEndPeriod(1);

    if (ctrl_thread.joinable()) ctrl_thread.detach();
    return 0;
}

int main(int argc, char** argv) {
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);

    std::string mode = "loopback";
    std::string in_dev;
    std::string out_dev;
    std::string strength = "medium";

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--mode" && i + 1 < argc) mode = argv[++i];
        else if (a == "--in" && i + 1 < argc) in_dev = argv[++i];
        else if (a == "--out" && i + 1 < argc) out_dev = argv[++i];
        else if (a == "--strength" && i + 1 < argc) strength = argv[++i];
    }

    int rc = run_live(mode, in_dev, out_dev, strength);
    CoUninitialize();
    return rc;
}
