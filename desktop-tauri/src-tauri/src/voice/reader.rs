//! The voices of this computer (ADR-099): they read an answer aloud without a provider, without
//! the internet and for free. Only Windows has some that a program can ask for its sound.

use serde::Serialize;

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct Reader {
    pub id: String,
    pub name: String,
    /// BCP-47, as "ar-SA".
    pub language: String,
}

/// 16 bit in one channel, at the rate of the loudspeaker's line.
pub fn read(text: &str, chosen: Option<&str>, languages: &[String]) -> Result<Vec<i16>, String> {
    let all = voices();
    if all.is_empty() {
        return Err("This computer has no voice that Lycosa can use".into());
    }
    let wanted = language_of(text, languages);
    let voice = pick(&all, &wanted, chosen).ok_or_else(|| {
        format!(
            "This computer has no voice for {wanted}. Add one in the settings of Windows, \
             under Time & language, Speech"
        )
    })?;
    let wav = system::speak(text, &voice.id)?;
    let (rate, samples) = from_wav(&wav).ok_or("The voice of this computer gave no sound")?;
    Ok(super::sound::at_the_line(rate, samples))
}

pub fn voices() -> Vec<Reader> {
    system::voices()
}

fn base(tag: &str) -> String {
    tag.split('-').next().unwrap_or_default().to_lowercase()
}

/// The voice for a language: the chosen one when it speaks it, then one of the same country.
fn pick<'a>(all: &'a [Reader], language: &str, chosen: Option<&str>) -> Option<&'a Reader> {
    let able = || all.iter().filter(|v| base(&v.language) == base(language));
    able()
        .find(|v| chosen == Some(&v.id))
        .or_else(|| able().find(|v| v.language.eq_ignore_ascii_case(language)))
        .or_else(|| able().next())
}

/// Letters that only some languages are written in, and these languages.
const WRITTEN: [(std::ops::RangeInclusive<char>, &[&str]); 12] = [
    ('\u{0600}'..='\u{06FF}', &["ar", "fa", "ur"]),
    ('\u{0590}'..='\u{05FF}', &["he"]),
    ('\u{0400}'..='\u{04FF}', &["ru", "uk"]),
    ('\u{0370}'..='\u{03FF}', &["el"]),
    ('\u{0900}'..='\u{097F}', &["hi"]),
    ('\u{0980}'..='\u{09FF}', &["bn"]),
    ('\u{0B80}'..='\u{0BFF}', &["ta"]),
    ('\u{0E00}'..='\u{0E7F}', &["th"]),
    ('\u{AC00}'..='\u{D7AF}', &["ko"]),
    ('\u{3040}'..='\u{30FF}', &["ja"]),
    ('\u{4E00}'..='\u{9FFF}', &["zh", "cmn", "ja"]),
    ('\u{0E80}'..='\u{0EFF}', &["lo"]),
];

/// What a sentence is written in: of the user's languages the first that fits its letters.
/// Names in other letters stand in many sentences, so a quarter of the letters is enough.
fn language_of(text: &str, languages: &[String]) -> String {
    let letters = text.chars().filter(|c| c.is_alphabetic()).count();
    let own = WRITTEN.iter().find(|(range, _)| {
        let count = text.chars().filter(|c| range.contains(c)).count();
        count > 0 && count * 4 >= letters
    });
    let fits = |tag: &&String| match own {
        Some((_, known)) => known.contains(&base(tag).as_str()),
        None => !WRITTEN
            .iter()
            .any(|(_, known)| known.contains(&base(tag).as_str())),
    };
    let other = own.map_or("en", |(_, known)| known[0]);
    languages
        .iter()
        .find(fits)
        .cloned()
        .unwrap_or_else(|| other.into())
}

/// (rate, the samples) of a WAV file with 16 bit; of two channels the first.
fn from_wav(wav: &[u8]) -> Option<(u32, Vec<i16>)> {
    let number = |at: usize, long: usize| -> Option<usize> {
        let bytes = wav.get(at..at + long)?;
        Some(bytes.iter().rev().fold(0, |n, b| n << 8 | usize::from(*b)))
    };
    if wav.get(..4)? != b"RIFF" || wav.get(8..12)? != b"WAVE" {
        return None;
    }
    let (mut at, mut form) = (12, None);
    loop {
        let (name, long) = (wav.get(at..at + 4)?, number(at + 4, 4)?);
        let inside = at + 8;
        match name {
            b"fmt " => {
                form = Some((
                    number(inside + 2, 2)?,
                    number(inside + 4, 4)?,
                    number(inside + 14, 2)?,
                ));
            }
            b"data" => {
                let (channels, rate, bits) = form?;
                if bits != 16 || channels == 0 {
                    return None;
                }
                let sound = &wav[inside..wav.len().min(inside.saturating_add(long))];
                let samples = sound
                    .chunks_exact(2 * channels)
                    .map(|all| i16::from_le_bytes([all[0], all[1]]))
                    .collect();
                return Some((u32::try_from(rate).ok()?, samples));
            }
            _ => {}
        }
        at = inside.checked_add(long + long % 2)?;
    }
}

#[cfg(windows)]
mod system {
    use super::Reader;
    use windows::core::HSTRING;
    use windows::Media::SpeechSynthesis::{SpeechSynthesizer, VoiceInformation};
    use windows::Storage::Streams::DataReader;

    fn all() -> windows::core::Result<Vec<VoiceInformation>> {
        Ok(SpeechSynthesizer::AllVoices()?.into_iter().collect())
    }

    pub fn voices() -> Vec<Reader> {
        let of = |voice: &VoiceInformation| -> windows::core::Result<Reader> {
            Ok(Reader {
                id: voice.Id()?.to_string(),
                name: voice.DisplayName()?.to_string(),
                language: voice.Language()?.to_string(),
            })
        };
        match all() {
            Ok(voices) => voices.iter().filter_map(|v| of(v).ok()).collect(),
            Err(error) => {
                log::warn!("the voices of Windows: {error}");
                Vec::new()
            }
        }
    }

    pub fn speak(text: &str, voice: &str) -> Result<Vec<u8>, String> {
        let sound = || -> windows::core::Result<Vec<u8>> {
            let speaker = SpeechSynthesizer::new()?;
            if let Some(voice) = all()?.iter().find(|v| v.Id().is_ok_and(|id| id == *voice)) {
                speaker.SetVoice(voice)?;
            }
            let stream = speaker
                .SynthesizeTextToStreamAsync(&HSTRING::from(text))?
                .join()?;
            let long = stream.Size()? as u32;
            let reader = DataReader::CreateDataReader(&stream.GetInputStreamAt(0)?)?;
            let mut bytes = vec![0; reader.LoadAsync(long)?.join()? as usize];
            reader.ReadBytes(&mut bytes)?;
            Ok(bytes)
        };
        sound().map_err(|error| format!("The voice of Windows doesn't work: {error}"))
    }
}

#[cfg(not(windows))]
mod system {
    use super::Reader;

    pub fn voices() -> Vec<Reader> {
        Vec::new()
    }

    pub fn speak(_text: &str, _voice: &str) -> Result<Vec<u8>, String> {
        Err("This computer has no voice that Lycosa can use".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn voice(id: &str, language: &str) -> Reader {
        Reader {
            id: id.into(),
            name: id.into(),
            language: language.into(),
        }
    }

    fn tags(all: &[&str]) -> Vec<String> {
        all.iter().map(|t| t.to_string()).collect()
    }

    #[test]
    fn a_sentence_is_read_in_the_language_of_its_letters() {
        let mine = tags(&["en-US", "ar-SA", "de-DE"]);
        for (text, wanted) in [
            ("فتحت Notepad", "ar-SA"),
            ("Bots is open.", "en-US"),
            ("42", "en-US"),
        ] {
            assert_eq!(language_of(text, &mine), wanted, "{text}");
        }
        assert_eq!(language_of("مرحبا", &tags(&["en-US"])), "ar");
        assert_eq!(language_of("hello", &tags(&["ar-SA"])), "en");
        assert_eq!(language_of("これは本です", &tags(&["ja-JP"])), "ja-JP");
    }

    #[test]
    fn the_chosen_voice_reads_only_what_it_can() {
        let all = [
            voice("zira", "en-US"),
            voice("george", "en-GB"),
            voice("hoda", "ar-EG"),
            voice("naayf", "ar-SA"),
        ];
        let id = |language, chosen| pick(&all, language, chosen).map(|v| v.id.as_str());
        assert_eq!(id("ar-SA", Some("george")), Some("naayf"));
        assert_eq!(id("en-US", Some("george")), Some("george"));
        assert_eq!(id("ar", None), Some("hoda"));
        assert_eq!(id("de-DE", None), None);
    }

    #[test]
    fn a_wav_file_is_read_also_when_it_has_more_in_it() {
        let mut wav =
            b"RIFF\0\0\0\0WAVEfmt \x10\0\0\0\x01\0\x02\0\x80\x3e\0\0\0\0\0\0\x04\0\x10\0".to_vec();
        wav.extend_from_slice(b"LIST\x03\0\0\0abc\0");
        wav.extend_from_slice(b"data\xff\xff\xff\xff\x01\0\x09\0\x02\0\x09\0");
        assert_eq!(from_wav(&wav), Some((16_000, vec![1, 2])));
        assert_eq!(from_wav(b"nothing"), None);
        assert_eq!(from_wav(&wav[..20]), None);
    }

    #[test]
    fn a_computer_without_voices_says_so() {
        if voices().is_empty() {
            assert!(read("hi", None, &[]).unwrap_err().contains("no voice"));
        }
    }
}
