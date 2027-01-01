"""Ears and voices on their own (ADR-099), for a talk without a live model: one request makes
text of a recording, another one makes sound of a sentence. What the adapters share for it.

Checked 2027-01-01: https://console.groq.com/docs/speech-to-text,
https://console.groq.com/docs/text-to-speech/orpheus,
https://developers.openai.com/api/reference/resources/audio.md (OpenAI ends its own voices for
this way on 2027-01-06, so they are not offered),
https://ai.google.dev/gemini-api/docs/generate-content/speech-generation.
"""

import io
import re
import wave
from typing import Any, NamedTuple

from app.llm.errors import MalformedResponseError, UnsupportedCapabilityError
from app.llm.types import Usage

HEARD_RATE = 16_000  # what the app's microphone gives: 16 bit, one channel
SENTENCE = 180  # characters: Groq's voices take at most 200 at once
NOBODY = "-"  # what a model that only writes is told to write for silence
# the voices that Google's guide to the Live API names; its other voice models have the same
GOOGLE_VOICES = (
    "Kore Achernar Achird Algenib Algieba Alnilam Aoede Autonoe Callirrhoe Charon Despina "
    "Enceladus Erinome Fenrir Gacrux Iapetus Laomedeia Leda Orus Puck Pulcherrima Rasalgethi "
    "Sadachbia Sadaltager Schedar Sulafat Umbriel Vindemiatrix Zephyr Zubenelgenubi"
).split()

_EARS = re.compile(r"whisper|transcribe", re.I)
_NO_EARS = re.compile(r"realtime|live|diarize", re.I)
_GOOGLE_EARS = re.compile(r"gemini-(?!.*(tts|image|live|audio|embedding|robotics|computer)).*flash")
READERS = {
    "canopylabs/orpheus-arabic-saudi": "abdullah fahad sultan lulwa noura aisha".split(),
    "canopylabs/orpheus-v1-english": "troy daniel austin hannah diana autumn".split(),
}
# Whisper names a language by its English name, and knows these three by another code
_CODES = {"cmn": "zh", "nb": "no", "fil": "tl"}
_NAMES = dict(
    pair.split(":")
    for pair in (
        "ar:arabic bn:bengali cs:czech da:danish de:german el:greek en:english es:spanish "
        "fa:persian fi:finnish tl:tagalog fr:french he:hebrew hi:hindi hu:hungarian "
        "id:indonesian it:italian ja:japanese ko:korean ms:malay no:norwegian nl:dutch "
        "pl:polish pt:portuguese ro:romanian ru:russian sv:swedish sw:swahili ta:tamil "
        "th:thai tr:turkish uk:ukrainian ur:urdu vi:vietnamese zh:chinese"
    ).split()
)


def known(provider: str, model: str) -> dict[str, bool]:
    """What a model of a provider's list does with sound, by its name."""
    if provider == "gemini":
        if model.endswith("tts") or "-tts-" in model:
            return {"reads_aloud": True, "chat": False}
        return {"hears": True} if _GOOGLE_EARS.match(model) else {}
    if _EARS.search(model) and not _NO_EARS.search(model):
        return {"hears": True, "chat": False}
    return {"reads_aloud": True, "chat": False} if model in READERS else {}


def voices_of(provider: str, model: str) -> list[str]:
    if provider == "gemini":
        return GOOGLE_VOICES
    return READERS.get(model, [])


def codes(languages: list[str]) -> list[str]:
    """ar-SA and en-US as Whisper takes them: ar, en."""
    short = [tag.split("-")[0].lower() for tag in languages]
    return list(dict.fromkeys(_CODES.get(s, s) for s in short))


def as_wav(sound: bytes, rate: int = HEARD_RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(sound)
    return out.getvalue()


class Sound(NamedTuple):
    data: bytes  # 16 bit, one channel
    rate: int
    usage: Usage


def check_voice(provider: str, model: str, voice: str) -> None:
    if voice not in voices_of(provider, model):
        raise UnsupportedCapabilityError(
            "Lycosa doesn't know this voice. Choose another one in Settings, Voice assistant",
            provider=provider,
        )


def is_one_of(said: str, codes: list[str]) -> bool:
    """`said`: the language that Whisper took it for, as a name or as a code."""
    return said in codes or said in {_NAMES.get(c, c) for c in codes}


def sure(heard: dict[str, Any]) -> str:
    """Whisper writes something also for a cough or a door. It says itself when it doubts."""
    parts = heard.get("segments")
    if not isinstance(parts, list) or not parts:
        return str(heard["text"]).strip()

    def nobody(part: dict[str, Any]) -> bool:
        silent, sure = part.get("no_speech_prob"), part.get("avg_logprob")
        if not isinstance(silent, int | float) or not isinstance(sure, int | float):
            return False
        return silent > 0.6 and sure < -0.7

    whole = [p for p in parts if isinstance(p, dict) and not nobody(p)]
    return "".join(str(p.get("text") or "") for p in whole).strip()


def from_wav(wav: bytes, provider: str) -> tuple[bytes, int]:
    try:
        with wave.open(io.BytesIO(wav)) as file:
            if file.getsampwidth() != 2:
                raise wave.Error("not 16 bit")
            channels, rate = file.getnchannels(), file.getframerate()
            sound = file.readframes(len(wav))  # a stream's own length is often not known
    except (wave.Error, EOFError):
        raise MalformedResponseError(provider=provider) from None
    if channels > 1:
        sound = b"".join(sound[i : i + 2] for i in range(0, len(sound), 2 * channels))
    return sound[: len(sound) // 2 * 2], rate
