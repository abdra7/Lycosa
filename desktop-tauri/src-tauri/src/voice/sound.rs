//! Microphone and loudspeaker of a talk (ADR-095). Sound stays in memory for as long as it takes
//! to send or to play it, and is never written anywhere.

use std::any::Any;
use std::collections::VecDeque;
use std::f64::consts::PI;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{Device, ErrorKind, FromSample, Sample, SampleFormat, SizedSample, StreamConfig};
use serde::Serialize;
use tokio::sync::mpsc::{unbounded_channel, UnboundedReceiver, UnboundedSender};

use super::reader::Reader;

/// What the line takes, and what it gives: 16 bit, one channel.
pub const HEARD_RATE: u32 = 16_000;
pub const SPOKEN_RATE: u32 = 24_000;
/// 40 ms of what the microphone hears.
pub const FRAME: usize = HEARD_RATE as usize / 25;
/// The room still sounds for a moment after the loudspeaker is done.
const ECHO: Duration = Duration::from_millis(350);

pub enum Heard {
    Frame(Vec<i16>),
    Fault(String),
}

/// The open microphone. Dropped, it is closed.
pub struct Ears {
    pub frames: UnboundedReceiver<Heard>,
    pub open: Box<dyn Any + Send>,
}

pub trait Mouth: Send {
    fn say(&self, samples: &[i16]);
    /// Stop at once, and forget the rest.
    fn quiet(&self);
    fn speaking(&self) -> bool;
}

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct SoundDevice {
    pub id: String,
    pub name: String,
}

#[derive(Debug, Clone, Default, Serialize, PartialEq, Eq)]
pub struct Devices {
    pub inputs: Vec<SoundDevice>,
    pub outputs: Vec<SoundDevice>,
    /// Who of this computer itself can read aloud.
    pub voices: Vec<Reader>,
}

pub fn devices() -> Devices {
    let host = cpal::default_host();
    fn named(list: Result<impl Iterator<Item = Device>, cpal::Error>) -> Vec<SoundDevice> {
        list.into_iter()
            .flatten()
            .filter_map(|d| {
                Some(SoundDevice {
                    id: d.id().ok()?.to_string(),
                    name: d.description().ok()?.name().to_string(),
                })
            })
            .collect()
    }
    Devices {
        inputs: named(host.input_devices()),
        outputs: named(host.output_devices()),
        voices: super::reader::voices(),
    }
}

/// The chosen device; the one of the system when none is chosen or it isn't there any more.
fn device(chosen: Option<&str>, input: bool) -> Option<Device> {
    let host = cpal::default_host();
    chosen
        .and_then(|id| id.parse().ok())
        .and_then(|id| host.device_by_id(&id))
        .filter(|d| {
            if input {
                d.supports_input()
            } else {
                d.supports_output()
            }
        })
        .or_else(|| {
            if input {
                host.default_input_device()
            } else {
                host.default_output_device()
            }
        })
}

fn in_words(what: &str, error: &cpal::Error) -> String {
    match error.kind() {
        ErrorKind::PermissionDenied => format!(
            "This computer doesn't let Lycosa use the {what}. Allow it in the privacy settings of the system"
        ),
        ErrorKind::DeviceBusy => format!("Another program uses the {what} now"),
        ErrorKind::DeviceNotAvailable => format!("The {what} is not connected any more"),
        _ => format!("The {what} doesn't work: {error}"),
    }
}

/// Whether a stream goes on after this.
fn harmless(kind: ErrorKind) -> bool {
    matches!(
        kind,
        ErrorKind::DeviceChanged | ErrorKind::Xrun | ErrorKind::RealtimeDenied
    )
}

// --- the microphone ----------------------------------------------------------------

pub fn listen(chosen: Option<&str>) -> Result<Ears, String> {
    const WHAT: &str = "microphone";
    let device = device(chosen, true).ok_or("This computer has no microphone")?;
    let config = device
        .default_input_config()
        .map_err(|e| in_words(WHAT, &e))?;
    let (give, frames) = unbounded_channel();
    let ears = Listener {
        channels: usize::from(config.channels()).max(1),
        rate: Resampler::new(config.sample_rate(), HEARD_RATE),
        frame: Vec::with_capacity(FRAME * 2),
        give: give.clone(),
    };
    let fault = move |error: cpal::Error| {
        if !harmless(error.kind()) {
            let _ = give.send(Heard::Fault(in_words(WHAT, &error)));
        }
    };
    let format = config.sample_format();
    let config: StreamConfig = config.into();
    let stream = match format {
        SampleFormat::F32 => input::<f32>(&device, config, ears, fault),
        SampleFormat::I16 => input::<i16>(&device, config, ears, fault),
        SampleFormat::U16 => input::<u16>(&device, config, ears, fault),
        SampleFormat::I32 => input::<i32>(&device, config, ears, fault),
        other => return Err(format!("Lycosa can't read this microphone ({other})")),
    }
    .and_then(|stream| stream.play().map(|()| stream))
    .map_err(|e| in_words(WHAT, &e))?;
    Ok(Ears {
        frames,
        open: Box::new(stream),
    })
}

struct Listener {
    channels: usize,
    rate: Resampler,
    frame: Vec<i16>,
    give: UnboundedSender<Heard>,
}

impl Listener {
    fn hear(&mut self, one_channel: &[f32]) {
        let frame = &mut self.frame;
        self.rate.feed(one_channel, |s| frame.push(to_16_bit(s)));
        while self.frame.len() >= FRAME {
            let rest = self.frame.split_off(FRAME);
            let full = std::mem::replace(&mut self.frame, rest);
            let _ = self.give.send(Heard::Frame(full));
        }
    }
}

fn input<T: SizedSample>(
    device: &Device,
    config: StreamConfig,
    mut ears: Listener,
    fault: impl FnMut(cpal::Error) + Send + 'static,
) -> Result<cpal::Stream, cpal::Error>
where
    f32: FromSample<T>,
{
    device.build_input_stream(
        config,
        move |data: &[T], _: &_| {
            let mixed: Vec<f32> = data
                .chunks(ears.channels)
                .map(|all| all.iter().map(|s| f32::from_sample(*s)).sum::<f32>() / all.len() as f32)
                .collect();
            ears.hear(&mixed);
        },
        fault,
        None,
    )
}

// --- the loudspeaker ---------------------------------------------------------------

struct Playing {
    rate: Resampler,
    waits: VecDeque<f32>,
    last: Option<Instant>,
}

pub struct Loudspeaker {
    playing: Arc<Mutex<Playing>>,
    _stream: cpal::Stream,
}

fn held(playing: &Mutex<Playing>) -> MutexGuard<'_, Playing> {
    playing.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn speak(chosen: Option<&str>) -> Result<Loudspeaker, String> {
    const WHAT: &str = "loudspeaker";
    let device = device(chosen, false).ok_or("This computer has no loudspeaker")?;
    let config = device
        .default_output_config()
        .map_err(|e| in_words(WHAT, &e))?;
    let playing = Arc::new(Mutex::new(Playing {
        rate: Resampler::new(SPOKEN_RATE, config.sample_rate()),
        waits: VecDeque::new(),
        last: None,
    }));
    let format = config.sample_format();
    let config: StreamConfig = config.into();
    let from = playing.clone();
    let stream = match format {
        SampleFormat::F32 => output::<f32>(&device, config, from),
        SampleFormat::I16 => output::<i16>(&device, config, from),
        SampleFormat::U16 => output::<u16>(&device, config, from),
        SampleFormat::I32 => output::<i32>(&device, config, from),
        other => return Err(format!("Lycosa can't use this loudspeaker ({other})")),
    }
    .and_then(|stream| stream.play().map(|()| stream))
    .map_err(|e| in_words(WHAT, &e))?;
    Ok(Loudspeaker {
        playing,
        _stream: stream,
    })
}

fn output<T: SizedSample + FromSample<f32>>(
    device: &Device,
    config: StreamConfig,
    playing: Arc<Mutex<Playing>>,
) -> Result<cpal::Stream, cpal::Error> {
    let channels = usize::from(config.channels).max(1);
    device.build_output_stream(
        config,
        move |data: &mut [T], _: &_| {
            let mut playing = held(&playing);
            if !playing.waits.is_empty() {
                playing.last = Some(Instant::now());
            }
            for all in data.chunks_mut(channels) {
                let sample = T::from_sample(playing.waits.pop_front().unwrap_or(0.0));
                all.fill(sample);
            }
        },
        |error| log::warn!("the loudspeaker of a talk: {error}"),
        None,
    )
}

impl Mouth for Loudspeaker {
    fn say(&self, samples: &[i16]) {
        let mut playing = held(&self.playing);
        let given: Vec<f32> = samples.iter().map(|s| s.to_sample::<f32>()).collect();
        let Playing { rate, waits, .. } = &mut *playing;
        rate.feed(&given, |s| waits.push_back(s));
    }

    fn quiet(&self) {
        held(&self.playing).waits.clear();
    }

    fn speaking(&self) -> bool {
        let playing = held(&self.playing);
        !playing.waits.is_empty() || playing.last.is_some_and(|at| at.elapsed() < ECHO)
    }
}

// --- numbers -----------------------------------------------------------------------

fn to_16_bit(sample: f32) -> i16 {
    (sample.clamp(-1.0, 1.0) * f32::from(i16::MAX)) as i16
}

/// How loud a frame is, 0 to 1, for the picture of the microphone.
pub fn level(frame: &[i16]) -> f32 {
    let most = frame.iter().map(|s| s.unsigned_abs()).max().unwrap_or(0);
    f32::from(most) / f32::from(i16::MAX)
}

/// A whole sound at the rate that the loudspeaker takes.
pub fn at_the_line(rate: u32, samples: Vec<i16>) -> Vec<i16> {
    if rate == SPOKEN_RATE || rate == 0 {
        return samples;
    }
    let mut out = Vec::new();
    let mut from = Resampler::new(rate, SPOKEN_RATE);
    let given: Vec<f32> = samples.iter().map(|s| s.to_sample::<f32>()).collect();
    from.feed(&given, |s| out.push(to_16_bit(s)));
    from.feed(&vec![0.0; from.before.len() + 64], |s| {
        out.push(to_16_bit(s))
    });
    out
}

/// From one rate to another, piece by piece and without the whistling that leaving samples
/// out makes: each new sample is a weighted sum of the old ones around it.
pub struct Resampler {
    step: f64,
    cut: f64,
    reach: f64,
    before: Vec<f32>,
    at: f64,
}

impl Resampler {
    pub fn new(from: u32, to: u32) -> Self {
        let cut = (f64::from(to) / f64::from(from)).min(1.0);
        let reach = 12.0 / cut;
        Self {
            step: f64::from(from) / f64::from(to),
            cut,
            reach,
            before: vec![0.0; reach as usize],
            at: reach.floor(),
        }
    }

    pub fn feed(&mut self, samples: &[f32], mut give: impl FnMut(f32)) {
        self.before.extend_from_slice(samples);
        while self.at + self.reach < self.before.len() as f64 {
            let first = (self.at - self.reach).ceil().max(0.0) as usize;
            let last = (self.at + self.reach).floor() as usize;
            let mut sum = 0.0;
            for k in first..=last.min(self.before.len() - 1) {
                let x = k as f64 - self.at;
                let turned = PI * x * self.cut;
                let sinc = if turned.abs() < 1e-9 {
                    1.0
                } else {
                    turned.sin() / turned
                };
                let window = 0.5 + 0.5 * (PI * x / self.reach).cos();
                sum += f64::from(self.before[k]) * sinc * window * self.cut;
            }
            give(sum as f32);
            self.at += self.step;
        }
        let done = ((self.at - self.reach).floor().max(0.0) as usize).min(self.before.len());
        self.before.drain(..done);
        self.at -= done as f64;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(rate: u32, hertz: f64, seconds: f64) -> Vec<f32> {
        (0..(f64::from(rate) * seconds) as usize)
            .map(|n| (2.0 * PI * hertz * n as f64 / f64::from(rate)).sin() as f32 * 0.5)
            .collect()
    }

    fn through(from: u32, to: u32, hertz: f64, piece: usize) -> Vec<f32> {
        let mut rate = Resampler::new(from, to);
        let mut out = Vec::new();
        for part in tone(from, hertz, 0.5).chunks(piece) {
            rate.feed(part, |s| out.push(s));
        }
        out
    }

    fn loudest(samples: &[f32]) -> f32 {
        let middle = &samples[samples.len() / 4..samples.len() * 3 / 4];
        middle.iter().fold(0.0, |m, s| m.max(s.abs()))
    }

    #[test]
    fn a_voice_keeps_its_length_and_loudness() {
        for (from, to) in [
            (48_000, 16_000),
            (44_100, 16_000),
            (16_000, 16_000),
            (24_000, 48_000),
            (24_000, 44_100),
        ] {
            let out = through(from, to, 440.0, 480);
            let wanted = to as usize / 2;
            assert!(
                out.len().abs_diff(wanted) < 60,
                "{from} to {to}: {}",
                out.len()
            );
            assert!(
                (loudest(&out) - 0.5).abs() < 0.03,
                "{from} to {to}: {}",
                loudest(&out)
            );
        }
    }

    #[test]
    fn a_whole_sound_keeps_its_end() {
        let given: Vec<i16> = tone(16_000, 440.0, 0.1)
            .iter()
            .map(|s| to_16_bit(*s))
            .collect();
        let out = at_the_line(16_000, given.clone());
        assert!(out.len() >= given.len() * 3 / 2, "{}", out.len());
        assert_eq!(at_the_line(SPOKEN_RATE, given.clone()), given);
    }

    #[test]
    fn what_the_lower_rate_cannot_hold_is_left_out() {
        assert!(loudest(&through(48_000, 16_000, 12_000.0, 480)) < 0.02);
    }

    #[test]
    fn the_size_of_the_pieces_changes_nothing() {
        let (one, other) = (
            through(48_000, 16_000, 440.0, 480),
            through(48_000, 16_000, 440.0, 7),
        );
        assert!(one.iter().zip(&other).all(|(a, b)| (a - b).abs() < 1e-5));
    }

    #[test]
    fn the_microphone_gives_whole_frames() {
        let (give, mut frames) = unbounded_channel();
        let mut ears = Listener {
            channels: 1,
            rate: Resampler::new(48_000, HEARD_RATE),
            frame: Vec::new(),
            give,
        };
        for part in tone(48_000, 440.0, 0.3).chunks(441) {
            ears.hear(part);
        }
        let mut count = 0;
        while let Ok(Heard::Frame(frame)) = frames.try_recv() {
            assert_eq!(frame.len(), FRAME);
            count += 1;
        }
        assert!((6..=7).contains(&count), "{count}");
    }

    #[test]
    fn a_level_is_between_nothing_and_one() {
        assert_eq!(level(&[]), 0.0);
        assert!(level(&[i16::MIN, 0]) <= 1.01);
        assert_eq!(to_16_bit(5.0), i16::MAX);
    }
}
