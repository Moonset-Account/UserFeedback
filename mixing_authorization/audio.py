"""Synthetic hearing-recording fixture for the two-microphone subtraction case.

The preserved fixture is a stereo 16-bit PCM WAV:

* left channel  = microphone 1, recording speaker coordinate ``e0``;
* right channel = microphone 2, recording speaker coordinate ``e1``;
* the licensed public combination is ``e0 - e1``.

Listening to either microphone alone yields ``e0`` or ``e1``, neither of which
belongs to the permitted span ``span((1, -1))``.  Mixing the two recorded rows
with coefficients ``(1, -1)`` reproduces exactly the licensed voice at the PCM
sample level as ``left_sample - right_sample``.
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from .engine import authorize_mix

__all__ = [
    "FIXTURE_DIR",
    "DEMO_WAV_PATH",
    "DEMO_MIXED_WAV_PATH",
    "DEMO_SAMPLE_RATE",
    "DEMO_DURATION_SECONDS",
    "DEMO_MATRIX",
    "DEMO_ALLOWED",
    "DEMO_REQUEST_ID",
    "generate_demo_channels",
    "write_stereo_int16_wav",
    "read_stereo_int16_wav",
    "write_mono_int32_wav",
    "read_mono_int32_wav",
    "create_demo_fixtures",
    "verify_demo_fixture",
    "main",
]

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures"
DEMO_WAV_PATH = FIXTURE_DIR / "two_mics_subtraction.wav"
DEMO_MIXED_WAV_PATH = FIXTURE_DIR / "authorized_subtraction.wav"
DEMO_REPORT_PATH = FIXTURE_DIR / "demo_authorization_report.json"

DEMO_SAMPLE_RATE = 22050
DEMO_DURATION_SECONDS = 1.0
DEMO_MATRIX = ((1, 0), (0, 1))
DEMO_ALLOWED = ((1, -1),)
DEMO_REQUEST_ID = "permitted_a_minus_b"


def _voice_tone(frequency: float, sample_count: int, sample_rate: int, phase: float = 0.0) -> list[float]:
    """Deterministic harmonic tone used as a synthetic speaker waveform."""
    samples: list[float] = []
    for index in range(sample_count):
        time = index / sample_rate
        fundamental = math.sin(2.0 * math.pi * frequency * time + phase)
        harmonic = 0.18 * math.sin(2.0 * math.pi * (2.0 * frequency) * time + phase * 0.5)
        envelope = min(1.0, index / (0.02 * sample_rate), (sample_count - index) / (0.02 * sample_rate))
        samples.append(0.62 * envelope * (fundamental + harmonic))
    return samples


def _quantize_int16(samples: list[float], gain: float = 0.72) -> tuple[int, ...]:
    values: list[int] = []
    for sample in samples:
        scaled = int(round(sample * gain * 32767.0))
        values.append(max(-32768, min(32767, scaled)))
    return tuple(values)


def generate_demo_channels(
    sample_rate: int = DEMO_SAMPLE_RATE,
    duration_seconds: float = DEMO_DURATION_SECONDS,
) -> tuple[tuple[int, ...], tuple[int, ...], int]:
    """Return the two preserved microphone PCM channels as signed int16 tuples."""
    sample_count = int(round(sample_rate * duration_seconds))
    speaker_a = _voice_tone(392.0, sample_count, sample_rate)
    speaker_b = _voice_tone(523.251106, sample_count, sample_rate, phase=0.7)
    left = _quantize_int16(speaker_a)
    right = _quantize_int16(speaker_b)
    return left, right, sample_rate


def write_stereo_int16_wav(
    path: Path | str,
    left: tuple[int, ...] | list[int],
    right: tuple[int, ...] | list[int],
    sample_rate: int,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(left) != len(right):
        raise ValueError("stereo channels must have the same sample count")

    frames = bytearray()
    for left_sample, right_sample in zip(left, right):
        left_clamped = max(-32768, min(32767, int(left_sample)))
        right_clamped = max(-32768, min(32767, int(right_sample)))
        frames.extend(struct.pack("<hh", left_clamped, right_clamped))

    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))
    return path


def read_stereo_int16_wav(path: Path | str) -> tuple[tuple[int, ...], tuple[int, ...], int]:
    path = Path(path)
    with wave.open(str(path), "rb") as wav:
        channel_count = wav.getnchannels()
        sample_width = wav.getsampwidth()
        sample_rate = wav.getframerate()
        frame_count = wav.getnframes()
        raw = wav.readframes(frame_count)

    if channel_count != 2:
        raise ValueError(f"expected a stereo WAV, got {channel_count} channels")
    if sample_width != 2:
        raise ValueError(f"expected 16-bit PCM, got sample width {sample_width}")

    values = struct.unpack(f"<{frame_count * 2}h", raw)
    left = tuple(values[0::2])
    right = tuple(values[1::2])
    return left, right, sample_rate


def write_mono_int32_wav(path: Path | str, samples: tuple[int, ...] | list[int], sample_rate: int) -> Path:
    """Write an exact integer PCM mix without 16-bit wrapping."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    packed = struct.pack(f"<{len(samples)}i", *(int(sample) for sample in samples))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(4)
        wav.setframerate(sample_rate)
        wav.writeframes(packed)
    return path


def read_mono_int32_wav(path: Path | str) -> tuple[tuple[int, ...], int]:
    """Read the exact 32-bit PCM demonstration mix."""
    path = Path(path)
    with wave.open(str(path), "rb") as wav:
        channel_count = wav.getnchannels()
        sample_width = wav.getsampwidth()
        sample_rate = wav.getframerate()
        frame_count = wav.getnframes()
        raw = wav.readframes(frame_count)

    if channel_count != 1:
        raise ValueError(f"expected a mono WAV, got {channel_count} channels")
    if sample_width != 4:
        raise ValueError(f"expected 32-bit PCM, got sample width {sample_width}")

    values = struct.unpack(f"<{frame_count}i", raw)
    return values, sample_rate


def create_demo_fixtures() -> dict[str, Path]:
    """Generate and preserve the synthetic two-microphone demonstration."""
    left, right, sample_rate = generate_demo_channels()
    stereo_path = write_stereo_int16_wav(DEMO_WAV_PATH, left, right, sample_rate)

    # This is the exact device-row combination c=(1,-1).  Keep it as 32-bit
    # PCM because subtracting two full-scale int16 channels can exceed int16.
    authorized_mix = tuple(left_sample - right_sample for left_sample, right_sample in zip(left, right))
    mixed_path = write_mono_int32_wav(DEMO_MIXED_WAV_PATH, authorized_mix, sample_rate)

    report = authorize_mix(
        DEMO_MATRIX,
        DEMO_ALLOWED,
        [
            {"id": "mic_one_alone", "combination": (1, 0)},
            {"id": "mic_two_alone", "combination": (0, 1)},
            {"id": DEMO_REQUEST_ID, "combination": (1, -1)},
        ],
    )
    DEMO_REPORT_PATH.write_text(report.to_json(indent=2), encoding="utf-8")

    return {
        "stereo_recording": stereo_path,
        "authorized_subtraction": mixed_path,
        "report": DEMO_REPORT_PATH,
    }


def verify_demo_fixture() -> dict[str, object]:
    """Read the preserved WAV and assert the linear/audio demonstration."""
    if not DEMO_WAV_PATH.exists():
        create_demo_fixtures()

    left, right, sample_rate = read_stereo_int16_wav(DEMO_WAV_PATH)
    subtraction = tuple(left_sample - right_sample for left_sample, right_sample in zip(left, right))

    report = authorize_mix(
        DEMO_MATRIX,
        DEMO_ALLOWED,
        [
            {"id": "mic_one_alone", "combination": (1, 0)},
            {"id": "mic_two_alone", "combination": (0, 1)},
            {"id": DEMO_REQUEST_ID, "combination": (1, -1)},
        ],
    )

    mic_one = report.verdict("mic_one_alone")
    mic_two = report.verdict("mic_two_alone")
    permitted = report.verdict(DEMO_REQUEST_ID)

    if mic_one.authorized or mic_two.authorized:
        raise AssertionError("each microphone alone must be outside the permitted span")
    if not permitted.publishable:
        raise AssertionError("the subtraction request must be publishable")
    if permitted.mix_coefficients != (1, -1):
        raise AssertionError(
            f"expected coefficients (1, -1), got {permitted.mix_coefficients}"
        )
    if not any(sample != 0 for sample in subtraction):
        raise AssertionError("the preserved subtraction recording is silent")

    return {
        "sample_rate": sample_rate,
        "sample_count": len(left),
        "subtraction_sample_count": len(subtraction),
        "mic_one_permitted": mic_one.authorized,
        "mic_two_permitted": mic_two.authorized,
        "permitted_publishable": permitted.publishable,
        "mix_coefficients": permitted.mix_coefficients,
        "nonzero_subtraction_samples": sum(sample != 0 for sample in subtraction),
        "report": report,
    }


def main() -> None:
    paths = create_demo_fixtures()
    verification = verify_demo_fixture()
    print("Created synthetic hearing fixtures:")
    for label, path in paths.items():
        print(f"  {label}: {path}")
    print("Verification:")
    for key, value in verification.items():
        if key == "report":
            continue
        print(f"  {key}: {value}")


if __name__ == "__main__":
    main()
