# shorts-captions

Animated word-by-word captions for vertical videos (YouTube Shorts, Reels, TikTok) — pure ASS subtitles rendered by **ffmpeg + libass**, no After Effects, no paid apps.

![demo](examples/demo.png)

- the word being spoken is highlighted and gently scaled;
- numbers and key words get accent colours automatically;
- captions are grouped 2–4 words and kept out of the platform UI zones (bottom 25 %, right edge);
- 5 presets: `amber`, `box` (word on a plate), `ember` (glow), `stamp` (punchy), `cinema` (calm, for serious topics);
- works with any word timings `[{text, start, end}]` (edge-tts, Whisper, WhisperX…), or estimates them from plain text.

Born in a real production pipeline: it captions every Short on a documentary YouTube channel.

## Install

```bash
pip install fonttools          # font metrics for exact line widths
pip install edge-tts           # optional: voice-over + word timings
```
You also need `ffmpeg` with libass in PATH and the fonts used by the presets (all free on Google Fonts): Montserrat, Rubik, Unbounded, Russo One, Oswald. Put the .ttf files into `fonts/` next to the script or install them system-wide.

## Usage

```bash
# 1) optional: generate voice-over and word timings
python shorts_captions.py tts voice.txt voice.mp3 voice.words.json --voice en-US-GuyNeural --rate +10%

# 2) burn captions into your video
python shorts_captions.py burn video.mp4 voice.words.json out.mp4 --style cinema --fontsdir fonts
```

Try it with the bundled example:
```bash
python shorts_captions.py burn your_vertical_clip.mp4 examples/words.json out.mp4 --style amber
```

### Python API
```python
from shorts_captions import load_words, build_ass, estimate_words
words = load_words("voice.words.json")
open("captions.ass", "w", encoding="utf-8-sig").write(build_ass(words, 1080, 1920, style="ember"))
```

## Русский

Анимированные субтитры «слово за словом» для вертикальных роликов: подсветка текущего слова, акцентные цвета для цифр и ключевых слов, 5 стилей, только ffmpeg. Тайминги слов — из edge-tts, Whisper или примерная раскладка по слогам.

## License
MIT
