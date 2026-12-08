"""Put sound and the picture-in-picture on a silent video made by longform.py.

usage: longform_mix.py MIX.json [--out out.mp4] [--report] [--stems DIR]

MIX.json is described in README. Three layers (voice, dub, bgm) are levelled clip by clip, the lower ones ducked
while the upper ones play, summed, brought to the final loudness by one gain and limited."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from fractions import Fraction

import numpy as np
from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coop_video import FFMPEG                                              # noqa: E402

FFPROBE = os.path.join(os.path.dirname(FFMPEG), os.path.basename(FFMPEG).replace("ffmpeg", "ffprobe"))
SR = 48000
LAYERS = ("bgm", "dub", "voice")
LEVELS = {"voice": -16, "dub": -22, "bgm": -30, "duck_bgm_db": -8, "duck_dub_db": -6, "ramp": 0.2,
          "final": -14, "true_peak": -1.0}
SILENT = -60                    # LUFS; anything measured below is left as it is
AAC_MARGIN = 0.5                # dB the limiter starts under true_peak, as AAC overshoots
IMAGES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
PCM = ["-f", "f32le", "-ar", str(SR), "-ac", "2"]


def start_time(item: dict, timeline: dict) -> float:
    """Output second named by one of {"at": s}, {"seg": i}, {"said": n}, plus "offset"."""
    ways = [k for k in ("at", "seg", "said") if k in item]
    if len(ways) != 1:
        raise ValueError(f"needs exactly one of at, seg, said: {item}")
    way, value = ways[0], item[ways[0]]
    if way == "at":
        base = value
    elif way == "seg":
        if not 0 <= value < len(timeline["segments"]):
            raise ValueError(f"seg {value}: the timeline has {len(timeline['segments'])} segments")
        base = timeline["segments"][value]["out_start"]
    else:
        base = next((m["out_start"] for m in timeline["lines"] if m["said"] == value), None)
        if base is None:
            reason = next((d["reason"] for d in timeline["dropped"] if d["said"] == value), None)
            why = f"dropped: {reason}" if reason else "not dropped either: the edit table does not list it"
            raise ValueError(f"said {value} is not in the timeline's lines ({why})")
    return base + item.get("offset", 0)


# ---------- ffmpeg ----------
def run_ffmpeg(args: list, data: bytes | None = None) -> subprocess.CompletedProcess:
    done = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-y", *args], input=data, capture_output=True)
    if done.returncode:
        sys.exit("ffmpeg failed:\n" + done.stderr.decode(errors="replace")[-3000:])
    return done


def video_info(path: str) -> tuple[str, int]:
    """(frame rate as a fraction, number of frames) of the first video stream."""
    probe = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                            "stream=r_frame_rate,nb_read_packets", "-of", "json", path],
                           check=True, capture_output=True, text=True)
    stream = json.loads(probe.stdout)["streams"][0]
    return stream["r_frame_rate"], int(stream["nb_read_packets"])


def decode(path: str) -> np.ndarray:
    raw = run_ffmpeg(["-i", path, "-vn", *PCM, "-"]).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2)


def measure(source: str | np.ndarray) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) of a file or of samples. Silence reads -70 LUFS."""
    inputs, data = (["-i", source], None) if isinstance(source, str) else ([*PCM, "-i", "-"], source.tobytes())
    log = run_ffmpeg([*inputs, "-vn", "-af", "ebur128=peak=true:framelog=verbose", "-f", "null", "-"], data).stderr
    summary = log.decode(errors="replace").rpartition("Summary:")[2]
    return (float(re.search(r"I:\s+(\S+) LUFS", summary)[1]),
            max(-99.0, float(re.search(r"Peak:\s+(\S+) dBFS", summary)[1])))        # not -inf: it goes into JSON


def gain_to(samples: np.ndarray, target: float) -> float:
    """dB that brings the samples to `target` LUFS; 0 when they are too short or quiet to tell."""
    loudness = measure(samples)[0] if len(samples) else float("-inf")
    return target - loudness if loudness >= SILENT else 0.0


def amp(db):
    return (10 ** (np.asarray(db) / 20)).astype(np.float32)


# ---------- sound ----------
def audio_clips(config: dict, timeline: dict, duration: float, path) -> list[dict]:
    """Every sound with the output second it starts at, cut to the video: {layer, file, start, end, samples,
    gain_db}."""
    clips = []
    for layer in LAYERS:
        for item in config.get(layer, []):
            source = path(item["file"])
            samples = decode(source)
            if layer == "bgm":
                start = item.get("at", 0)
                samples = samples[round(item.get("from", 0) * SR):]
                length = round((min(item.get("until", duration), duration) - start) * SR)
                if item.get("loop") and len(samples):
                    samples = np.tile(samples, (max(0, length) // len(samples) + 1, 1))
                samples = samples[:max(0, length)]
            else:
                if layer == "dub" and "said" not in item:
                    raise ValueError(f"a dub needs said: {item}")
                start = start_time(item, timeline)
            head = max(0, round(-start * SR))
            start = max(0.0, start)
            samples = samples[head:][:max(0, round((duration - start) * SR))]
            clips.append({"layer": layer, "file": source, "start": start, "end": start + len(samples) / SR,
                          "samples": samples, "gain_db": item.get("gain_db", 0)})
    return clips


def duck(total: int, spans: list, depth_db: float, ramp: float) -> np.ndarray:
    """Gain per sample: depth_db inside the spans, reached over `ramp` seconds before and left over `ramp` after."""
    t, weight = np.arange(total) / SR, np.zeros(total)
    for start, end in spans:
        inside = np.minimum(t - start, end - t) / max(ramp, 1 / SR) + 1
        np.maximum(weight, np.clip(inside, 0, 1), out=weight)
    return amp(weight * depth_db)[:, None]


def mix_layers(clips: list, total: int, levels: dict) -> dict:
    stems = {layer: np.zeros((total, 2), np.float32) for layer in LAYERS}
    for c in clips:
        first = round(c["start"] * SR)
        part = c["samples"][:max(0, total - first)]
        stems[c["layer"]][first:first + len(part)] += part * amp(gain_to(part, levels[c["layer"]]) + c["gain_db"])
    for layer, above, depth in (("bgm", ("voice", "dub"), "duck_bgm_db"), ("dub", ("voice",), "duck_dub_db")):
        spans = [(c["start"], c["end"]) for c in clips if c["layer"] in above and len(c["samples"])]
        stems[layer] *= duck(total, spans, levels[depth], levels["ramp"])
    return stems


def encode_audio(samples: np.ndarray, out: str, true_peak: float) -> tuple[float, float]:
    """AAC file limited under true_peak; returns what is measured on it."""
    ceiling = true_peak - AAC_MARGIN
    for _ in range(4):
        limiter = (f"aresample={SR * 4},alimiter=limit={float(amp(ceiling)):.6f}:attack=5:release=50"
                   f":level=false:latency=true,aresample={SR},apad,atrim=end_sample={len(samples)}")
        run_ffmpeg([*PCM, "-i", "-", "-af", limiter, "-c:a", "aac", "-b:a", "192k", "-ar", str(SR), out],
                   samples.tobytes())
        loudness, peak = measure(out)
        if peak <= true_peak:
            return loudness, peak
        ceiling -= peak - true_peak + 0.2
    sys.exit(f"the true peak stays at {peak} dBTP, over {true_peak}")


def master(total: np.ndarray, out: str, levels: dict) -> tuple[float, float, float]:
    """One fixed gain over the whole mix, then the limiter: (gain dB, LUFS, dBTP) of the file written. What the
    limiter takes off the loud parts is made up by raising that gain, so little speech cannot end up quiet."""
    gain = gain_to(total, levels["final"])
    for tries_left in range(5, -1, -1):
        loudness, peak = encode_audio(total * amp(gain), out, levels["true_peak"])
        if not tries_left or loudness < SILENT or abs(levels["final"] - loudness) <= 0.5:
            return gain, loudness, peak
        gain += levels["final"] - loudness


# ---------- picture ----------
def rounded(w: int, h: int, inset: int, radius: int) -> Image.Image:
    """Coverage mask of a rounded rectangle `inset` px inside a w x h box, antialiased."""
    ss = 4
    mask = Image.new("L", (w * ss, h * ss))
    ImageDraw.Draw(mask).rounded_rectangle(
        [inset * ss, inset * ss, (w - inset) * ss - 1, (h - inset) * ss - 1], radius=max(0, radius) * ss, fill=255)
    return mask.resize((w, h), Image.LANCZOS)


def pip_filters(pip: dict, timeline: dict, rate: str, duration: float, path, work: str) -> tuple[list, str, list]:
    """(ffmpeg input arguments after the video, filter graph ending in [v], the clips' times)."""
    x, y, w, h = pip.get("box", timeline["pip_box"])
    radius, border = pip.get("radius", 28), pip.get("border", 6)
    fps = float(Fraction(rate))
    fill = f"format=rgba,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={rate}"

    idle = path(pip["idle"])
    still = idle.lower().endswith(IMAGES)
    inputs = (["-loop", "1", "-framerate", rate] if still else ["-stream_loop", "-1"]) + ["-i", idle]
    graph, top, times = [f"[1:v]{fill},setpts=PTS-STARTPTS[p0]"], "p0", []
    for n, clip in enumerate(pip.get("clips", []), 1):
        source = path(clip["file"])
        first = round(start_time(clip, timeline) * fps)
        inputs += ["-i", source]
        skip = f",trim=start_frame={-first}" if first < 0 else ""
        graph.append(f"[{n + 1}:v]{fill}{skip},setpts=PTS-STARTPTS+{max(0, first)}[c{n}]")
        graph.append(f"[{top}][c{n}]overlay=eof_action=pass:format=rgb[p{n}]")
        top = f"p{n}"
        clip_rate, clip_frames = video_info(source)
        end = first / fps + float(clip_frames / Fraction(clip_rate))
        times.append({"layer": "pip", "file": source, "start": min(duration, max(0, first) / fps),
                      "end": min(duration, max(0.0, end))})

    mask = rounded(w, h, 0, radius)
    mask.save(os.path.join(work, "mask.png"))
    next_input = 2 + len(times)
    inputs += ["-i", os.path.join(work, "mask.png")]
    if border:
        ring = Image.new("RGBA", (w, h), tuple(pip.get("border_color", [255, 255, 255])) + (0,))
        ring.putalpha(ImageChops.invert(rounded(w, h, border, radius - border)))
        ring.save(os.path.join(work, "ring.png"))
        inputs += ["-i", os.path.join(work, "ring.png")]
        graph.append(f"[{top}][{next_input + 1}:v]overlay=format=rgb[framed]")
        top = "framed"
    graph.append(f"[{top}]format=rgba[box];[{next_input}:v]format=gray[mask];[box][mask]alphamerge[pip]")
    graph.append(f"[0:v][pip]overlay={x}:{y}:shortest=1,format=yuv420p[v]")
    return inputs, ";".join(graph), times


# ---------- all of it ----------
def render(config_path: str, out: str, stems_dir: str | None) -> dict:
    base = os.path.dirname(os.path.abspath(config_path))
    with open(config_path, encoding="utf-8-sig") as f:
        config = json.load(f)

    def path(name: str) -> str:
        full = os.path.join(base, name)
        if not os.path.isfile(full):
            raise ValueError(f"no such file: {full}")
        return full

    video = path(config["video"])
    if os.path.exists(out) and os.path.samefile(out, video):
        raise ValueError(f"{out} is the input video; give another --out")
    with open(path(config["timeline"]), encoding="utf-8-sig") as f:
        timeline = json.load(f)
    levels = {**LEVELS, **config.get("levels", {})}
    rate, frames = video_info(video)
    duration = float(frames / Fraction(rate))

    clips = audio_clips(config, timeline, duration, path)
    stems = mix_layers(clips, round(duration * SR), levels)
    with tempfile.TemporaryDirectory() as work:
        sound = os.path.join(work, "sound.m4a")
        gain, loudness, peak = master(sum(stems.values()), sound, levels)
        stems = {layer: s * amp(gain) for layer, s in stems.items()}
        if stems_dir:
            os.makedirs(stems_dir, exist_ok=True)
            for layer, samples in stems.items():
                run_ffmpeg([*PCM, "-i", "-", "-c:a", "pcm_f32le", os.path.join(stems_dir, layer + ".wav")],
                           samples.tobytes())
        inputs, picture, pip_times = [], [], []
        if "pip" in config:
            inputs, graph, pip_times = pip_filters(config["pip"], timeline, rate, duration, path, work)
            picture = ["-filter_complex", graph]
        run_ffmpeg(["-i", video, *inputs, "-i", sound, *picture,
                    "-map", "[v]" if picture else "0:v:0", "-map", f"{inputs.count('-i') + 1}:a",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-r", rate, "-frames:v", str(frames), "-c:a", "copy", out])

    layers = {layer: measure(s)[0] for layer, s in stems.items()}
    heard = [{k: c[k] for k in ("layer", "file", "start", "end")} for c in clips]
    return {"duration": duration, "final": {"lufs": loudness, "true_peak": peak},
            "layers": {layer: value if value > -70 else None for layer, value in layers.items()},
            "clips": heard + pip_times}


def main():
    ap = argparse.ArgumentParser(description="silent longform video + MIX.json -> video with sound and PIP")
    ap.add_argument("mix")
    ap.add_argument("--out", help="default: next to MIX.json, <name>.mp4")
    ap.add_argument("--report", action="store_true", help="print loudness and clip times, also to <out>.mix.json")
    ap.add_argument("--stems", help="folder for voice.wav, dub.wav, bgm.wav as mixed, before the limiter")
    a = ap.parse_args()
    out = os.path.abspath(a.out or os.path.splitext(a.mix)[0] + ".mp4")
    report_path = os.path.splitext(out)[0] + ".mix.json"
    if a.report and os.path.abspath(a.mix) == report_path:
        ap.error(f"--report would overwrite {a.mix}; give another --out")
    try:
        report = render(a.mix, out, a.stems)
    except ValueError as e:
        sys.exit(f"error: {e}")
    if a.report:
        text = json.dumps(report, ensure_ascii=False, indent=2)
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print(text)
    print(f"wrote {out} ({report['duration']:.2f} s, {report['final']['lufs']:.1f} LUFS, "
          f"{report['final']['true_peak']:.1f} dBTP)")


if __name__ == "__main__":
    main()
