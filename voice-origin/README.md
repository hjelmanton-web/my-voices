# Voice Origin Analyzer

A Discord bot that listens to **one person who has agreed to it** and estimates where in Great Britain
their speech sounds like, with a confidence level and the evidence behind it. It also says how
British they sound at all, and which other countries fit. Everything runs on your own computer, with
open models and no paid services.

**Read this first.** It guesses how someone *sounds*, not where they are from. An accent reflects
where and from whom a person learned to speak, and nothing about nationality, ethnicity or
citizenship. For a typical British person it would name the right part of Britain about 6 times in 10.
It is good at Scottish and southern accents and poor at Welsh and Midlands ones
([details](#how-accurate-is-it)).
Treat it as a conversation starter, never as a fact about a person.

## Architecture

```
Discord voice channel
      │  encrypted packets
      ▼
discord_bot/receiver.py    drops everyone except the consenting participant, before decryption
      │  48 kHz frames
      ▼
audio/segmenter.py         joins speech into 6–12 s windows, in memory only
      │  16 kHz windows
      ▼
pipeline.py (worker thread)
      ├─ speech/transcriber.py       words + language        Whisper (faster-whisper)
      ├─ speech/phonemes.py          sounds actually made    wav2vec2 phoneme model
      ├─ analysis/acoustic.py        overall accent          GenAID, L1 and CommonAccent models
      ├─ analysis/british.py         which part of Britain   trained for this project
      ├─ analysis/lexical.py         words, expressions, sentence patterns     data/markers.json
      └─ analysis/pronunciation.py   compares sounds with words
      │
      ▼
analysis/estimator.py      combines everything over the whole session
      │
      ├─ dashboard/        http://127.0.0.1:8765
      └─ /origin result    in Discord, visible to the participant only

session.py                 consent, pause, time limit, erasing
```

Each layer knows nothing about the ones above it: the analysis can be run on a WAV file without
Discord, and Discord could be replaced by another audio source that calls `Session.on_frame`.

### Libraries

| Library | Used for |
|---|---|
| discord.py 2.7.1 (pinned) | bot, commands, voice connection |
| davey 0.1.x (pinned) | Discord's end-to-end voice encryption (DAVE) |
| faster-whisper | speech recognition, language detection, voice activity detection |
| torch, transformers | accent and phoneme models |
| aiohttp | dashboard |

The two pins matter. Discord has required end-to-end encryption in voice calls since March 2026,
so a bot that cannot decrypt it hears nothing. discord.py takes part in the encryption but cannot
receive, so `receiver.py` adds that half using discord.py's internals. davey 0.2 changed how keys
are activated in a way discord.py 2.7.1 does not handle, and audio then silently stays unreadable.
`tests/test_receiver.py` checks all this against real encryption, so run it before upgrading either.

### Models

| Model | Purpose | Licence |
|---|---|---|
| [GenAID](https://huggingface.co/jzmzhong/accent-id-genaid) | English: 13 native varieties | MIT |
| [European accent in English](https://huggingface.co/camillebrl/european_accent_in_english_classification) | English as a second language: 16 first languages | MIT (built on an Orange model under CC BY-SA 3.0) |
| CommonAccent [Spanish](https://huggingface.co/Jzuluaga/accent-id-commonaccent_xlsr-es-spanish), [German](https://huggingface.co/Jzuluaga/accent-id-commonaccent_xlsr-de-german), [Italian](https://huggingface.co/Jzuluaga/accent-id-commonaccent_xlsr-it-italian) | regional varieties | MIT |
| [wav2vec2 phonemes](https://huggingface.co/facebook/wav2vec2-xlsr-53-espeak-cv-ft) | what was actually pronounced | Apache 2.0 |
| [Whisper](https://huggingface.co/Systran/faster-whisper-small) | words | MIT |

**British regions.** No open model tells Welsh from Northern English, so I trained a small one on top
of GenAID (`analysis/british.py`, 58 kB, included). It learned from 504 volunteers with a stated
region and 162 who only said "England" or came from the Midlands:
[OpenSLR 83](https://www.openslr.org/83/) (CC BY-SA 4.0), [VCTK](https://datashare.ed.ac.uk/handle/10283/3443)
(CC BY 4.0) and [Common Voice](https://commonvoice.mozilla.org/) (CC0). No recordings are included.
`scripts/train_british.py` repeats the training. If you pass the model on, credit those sources; since
one of them is share-alike, passing it on under CC BY-SA 4.0 is the safe choice.

The Voxlect dialect models cover more dialects, but the licence in their code repository forbids
using them to infer a person's location "at any geographical level". They are deliberately not used.

## Install

You need Python 3.10–3.13, about 10 GB of disk and 8 GB of free memory. An NVIDIA GPU helps but is
not required.

1. **Opus** (audio codec). Windows: nothing to do. macOS: `brew install opus`.
   Debian/Ubuntu: `sudo apt install libopus0`.

2. **The application**

   ```bash
   git clone https://github.com/hjelmanton-web/my-voices.git
   cd my-voices/voice-origin
   python -m venv .venv
   source .venv/bin/activate          # Windows: .venv\Scripts\activate
   pip install -e ".[dev]"
   ```

3. **A Discord bot**
   1. Open <https://discord.com/developers/applications> → *New Application*.
   2. *Bot* → *Reset Token* → copy the token. No privileged intents are needed.
   3. *OAuth2* → *URL Generator*: tick `bot` and `applications.commands`, then the permissions
      *View Channels*, *Send Messages* and *Connect*. Open the generated link and add the bot to
      your server.

4. **Configuration**

   ```bash
   cp .env.example .env               # Windows: copy .env.example .env
   ```

   Put the token in `DISCORD_TOKEN`. Setting `DISCORD_GUILD_ID` (right-click the server → *Copy
   Server ID*, with Developer Mode on) makes the commands appear at once. The file explains every
   other setting.

5. **Check and download the models**

   ```bash
   voice-origin check
   ```

## Use

```bash
voice-origin run
```

Open <http://127.0.0.1:8765>, join a voice channel and type `/origin start`.

| Command | Who | What |
|---|---|---|
| `/origin start` | anyone, for themselves | shows the consent text; listening starts after *I agree* |
| `/origin invite @member` | anyone | asks that person; only they can press the button |
| `/origin result` | participant | the result so far, visible only to them |
| `/origin pause`, `/origin resume` | participant | stop listening for a while |
| `/origin stop` | participant or moderator | ends the session and erases the result |

The first estimate appears after about 20 seconds of speech and settles over a few minutes.

To try the analysis without Discord, on a 16-bit WAV recording of a consenting speaker:

```bash
voice-origin file recording.wav
```

### Focus on Great Britain

`FOCUS_COUNTRY=GB` (the default) does two things for anyone speaking English:

- **Region** always answers "which part of Britain, *if* they are British?". It does so for foreign
  speakers too, where the answer means little, so read it together with the country.
- **Country** is nudged slightly towards the United Kingdom and Ireland.

Speech also counts as English unless Whisper is at least 90% sure of another language. Without this, it
sometimes takes Scottish English for Welsh.

Set `FOCUS_COUNTRY=none` to treat all countries alike.

## Consent and privacy

- Listening starts only when the participant presses *I agree*. Nobody can agree for them, and
  consent is asked for again every session.
- Other people's packets are dropped before decryption.
- Audio is held in memory for seconds and overwritten after analysis. Transcripts are discarded
  after each window; only matched regional words and tallies remain. Nothing is written to disk.
- Stopping, leaving the channel, or reaching the time limit erases everything, including the result.
- The dashboard has no login, so it is only reachable from the computer it runs on.

Before using this with other people, two things are your responsibility:

- **Discord's rules.** Its [Developer Policy](https://support-dev.discord.com/hc/en-us/articles/8563934450327-Discord-Developer-Policy)
  (July 2024 version) says API data may not be used to *profile Discord users, their identities, or
  their relationships*. A consenting friend on your own server is a mild case, but it is a grey
  area, and I would not offer this as a public bot without asking Discord.
- **Privacy law.** In the UK and the EU, a voice is personal data, and guesses about origin can count as
  especially sensitive data that needs explicit consent. The dialog is written for that, but
  this is not legal advice. Do not use the result for decisions about people.

## How accurate is it?

### Which part of Britain or Ireland?

Tested on 524 speakers. The model was retrained for each row without that row's recordings, so it could
not profit from recognising a studio or microphone:

| Recordings | Speakers | Right region (of five) |
|---|---|---|
| OpenSLR 83, read aloud | 115 | 75% |
| VCTK, read aloud in a studio | 64 | 77% |
| Common Voice, read aloud on home microphones | 325 | 75% |
| EdAcc, **real video calls** | 20 | 90% |

The average hides large differences between regions:

| Speaker from | Right | Usually mistaken for |
|---|---|---|
| Southern England | 104 of 117 (89%) | Northern England |
| Scotland | 130 of 150 (87%) | Northern England, Wales, Ireland |
| Ireland, north or south | 106 of 119 (89%) | Scotland |
| Northern England | 30 of 63 (48%) | Southern England |
| Wales | 27 of 75 (36%) | Southern or Northern England |
| The Midlands | 0 of 13 | not in the table above; see below |

Weighted by how many people live in each region of Britain, that is about 60%. Always answering
"Southern England" would score about 45%.

The percentage shown is close to the truth, so look at it before the region name:

| Shown | Actually right |
|---|---|
| 85–100% | 95% of 232 |
| 70–85% | 79% of 116 |
| 50–70% | 56% of 122 |
| under 50% | 30% of 54 |

Things to know about these numbers:

- **The Midlands cannot be recognised by sound.** There were only 13 speakers to learn from, and a
  Midlands class was never right in tests. The Midlands always get a share of the northern and southern
  probability, and only words such as "bostin" or "me duck" can put them first.
- **Northern Ireland and the Republic** could not be told apart by sound either. Again only words help.
- **Only 20 people were tested in real calls**, and none of them was Northern English or Welsh. Common
  Voice comes closest to calls for those.
- GenAID itself was trained on part of Common Voice, so that row may be somewhat too good for Scottish
  and Irish speakers.
- Cities or counties are out of reach. When a word is that specific, the evidence list says so
  ("howay – North East England").

### Which country?

Only English could be tested properly. I used [EdAcc](https://groups.inf.ed.ac.uk/edacc/), recordings
of real video calls between people with many different accents, which none of the models was trained
on. Each speaker contributed about 40 seconds. The calibration was fitted on one half of the
speakers; these are the results for the other half (59 people):

| Speakers whose country... | Number | First guess right | Right country in top three |
|---|---|---|---|
| is one the models can name | 41 | 59% | 66% |
| is not covered (for example Jamaica, China, Bulgaria) | 18 | 6% | – |
| **all** | **59** | **42%** | |

The percentage shown tells you how much to trust a guess (both halves, 119 people):

| Shown confidence | Label | Actually right |
|---|---|---|
| 70% and up | high | 14 of 14 |
| 40–70% | medium | 76% of 17 |
| 25–40% | low | 41% of 17 |
| under 25% | very low | 21% of 71 |

More than half of the guesses land in the bottom row. **Ignore those.** The groups are small, so read the
numbers as rough. Italian, Vietnamese, Indian and Spanish accents did best; American
ones were surprisingly weak, because the models confuse them with other native accents and with fluent
second-language speakers.

These are the results with the default focus on Britain. It recognised 10 of the 13 British speakers as
British (6 without the focus). The price: 24 of 99 speakers from elsewhere were also called British,
always at under 40% confidence.

This measures the accent models alone. Regional words and pronunciation findings add to that in
longer conversations, but their weights are set by hand and their effect on the result was not measured.
I did check the English pronunciation rules one by one, on 188 British and Irish readers, and kept those
that separate regions:

| Heard in | Southern England | Northern England | Wales | Scotland |
|---|---|---|---|---|
| long "ah" in *last*, *ask* | 94% | 36% | 74% | 24% |
| steady "oh" in *home*, *go* | 0% | 0% | 12% | 58% |

The r in *car* turned out to be a weak clue, and the northern vowel in *cup* cannot be heard by the
phoneme model at all. Regions outside
Britain and Ireland were not measured at all, for lack of recordings with known regions.

Two footnotes: EdAcc records first language, not country, so Spanish and Catalan speakers were counted as
Spain. And I chose how to display "not covered" after seeing both halves, which may flatter the
result slightly (the fitting half scores 57% where the table says 59%). The same goes for how strongly
the focus on Britain counts.

To repeat the test: `scripts/evaluate_edacc.py` (accuracy), `scripts/fit_calibration.py` (calibration).

## Limitations

- **Region is much harder than country.** No open model recognises, say, Skåne or Yorkshire directly
  from sound. Except for Britain and the Spanish and Italian regions, region rests on a
  few telling words and sounds, so "Not enough regional evidence yet" is the usual and correct
  answer. The lists in `data/markers.json` are short and hand-made: extend them for the regions
  you care about.
- **Whisper tidies up dialect.** It often writes "inte" for "int" and "want to" for "wanna", which
  hides dialect words before the analysis sees them.
- **Accents mix.** People move, have parents from elsewhere, adapt to whoever they talk to, or learned
  English from American television. The nearest accent is then not the place they come from.
- **Neighbours blur.** US/Canada, Australia/New Zealand and Czech/Slovak are confused even by humans.
- **Only listed places can be named.** Many second-language accents in English, Swedish among them,
  have no model. Those speakers should land on "Somewhere the models do not cover", but are
  sometimes given a wrong country instead.
- **Outside English**, the country rests mostly on the language itself, and confidence has not been
  checked against real recordings. Swedish has no acoustic accent model, only r-sounds and words.
- **Headsets, noise suppression and compression** remove some of the detail that distinguishes accents.
- **The training data is uneven**: mostly volunteers reading aloud, with more men and more speakers from
  rich countries. Expect worse results for groups that are missing from it.
- **Speed.** On a 4-core machine without a GPU, 10 seconds of English speech take about 9 seconds to analyse,
  using about 6 GB of memory. That just keeps up with someone who never pauses. On a slower machine, set
  `WHISPER_MODEL=base` or `ENABLE_PHONEMES=false`.

## Troubleshooting

| Symptom | Cause |
|---|---|
| "Audio arrives but cannot be decrypted" | wrong davey version. Run `pip install "davey<0.2"`, then `pytest tests/test_receiver.py` |
| "No audio from the participant yet" | they are muted, or use push-to-talk |
| The commands do not show up | set `DISCORD_GUILD_ID`, restart the bot, reload Discord with Ctrl+R |
| "Opus library is missing" | see Install, step 1 |
| Stretches of speech are skipped | use `WHISPER_MODEL=base`, or `ENABLE_PHONEMES=false` |

## Extending

- **More regional words:** add entries to `src/voice_origin/analysis/data/markers.json`. `pytest` checks
  that every place name exists.
- **More places:** add them to `countries` in `places.json`.
- **Another pronunciation rule:** add a `Rule` in `analysis/pronunciation.py`.
- **Another accent model:** add a `ModelSpec` in `analysis/acoustic.py` and its labels to `places.json`.

## Tests

```bash
pytest
```
