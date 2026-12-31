"""shorts-captions — animated word-by-word captions for vertical videos (Shorts / Reels / TikTok).

Pure ASS subtitles rendered by libass through ffmpeg: the current word is highlighted, numbers and key
words get accent colours, five style presets (amber, box, ember, stamp, cinema).

    # 1) voice-over + word timings with edge-tts (optional, any [{text,start,end}] JSON works, e.g. from Whisper)
    python shorts_captions.py tts voice.txt voice.mp3 voice.words.json [--voice en-US-GuyNeural] [--rate +10%]
    # 2) burn captions into a video
    python shorts_captions.py burn video.mp4 voice.words.json out.mp4 [--style amber] [--font "Montserrat Black"] [--fontsdir fonts]

API:
    words = load_words('voice.words.json')
    ass   = build_ass(words, 1080, 1920, style='cinema')
    words = estimate_words(text, start, end)   # no timings? spread words by syllables and punctuation
"""
import asyncio, difflib, glob, json, os, re, subprocess, sys

STUDIO = os.path.dirname(os.path.abspath(__file__))  # fonts/ next to the script is searched first
FONT_DIRS = [os.path.join(STUDIO, 'fonts'), r'C:\Windows\Fonts',
             os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Microsoft', 'Windows', 'Fonts')]
EDGE_PY = os.path.join(os.environ.get('APPDATA', ''), 'uv', 'tools', 'edge-tts', 'Scripts', 'python.exe')

def norm(s):
    return re.sub(r'[^0-9a-zа-яё]', '', s.lower())

# ======================================================================
# 1. Тайминги слов из edge-tts
# ======================================================================

async def _tts_async(text, mp3, voice, rate):
    import edge_tts
    c = edge_tts.Communicate(text, voice, rate=rate, boundary='WordBoundary')
    words = []
    with open(mp3, 'wb') as f:
        async for ch in c.stream():
            if ch['type'] == 'audio':
                f.write(ch['data'])
            elif ch['type'] == 'WordBoundary':
                a = ch['offset'] / 1e7
                words.append({'text': ch['text'], 'start': round(a, 3), 'end': round(a + ch['duration'] / 1e7, 3)})
    return words

def tts(text, mp3, words_json, srt=None, voice='ru-RU-DmitryNeural', rate='+40%'):
    """Озвучка одним запросом + тайминги слов (voice.words.json) + по желанию .srt по предложениям."""
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        if not os.path.exists(EDGE_PY):
            raise
        tf = words_json + '.txt'
        with open(tf, 'w', encoding='utf-8') as f: f.write(text)
        cmd = [EDGE_PY, os.path.abspath(__file__), 'tts', tf, mp3, words_json, '--voice', voice, '--rate', rate]
        if srt: cmd += ['--srt', srt]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180,
                           env={**os.environ, 'PYTHONUTF8': '1'})
        os.remove(tf)
        if r.returncode: raise RuntimeError('edge-tts: ' + (r.stderr or r.stdout)[-600:])
        return load_words(words_json)
    import time
    for i, pause in enumerate((15, 60, 0)):   # сервис Microsoft временами отказывает («No audio received»)
        try:
            words = asyncio.run(_tts_async(text, mp3, voice, rate))
            # бывает, что звук пришёл целиком, а WordBoundary оборвались (27.10, Ташкент: 19 слов из ~120)
            if words and len(words) >= 0.9 * len(_tokens(text)): break
            raise RuntimeError(f'edge-tts прислал тайминги для {len(words)} из {len(_tokens(text))} слов')
        except Exception:
            if not pause: raise
            time.sleep(pause)
    with open(words_json, 'w', encoding='utf-8') as f:
        json.dump({'voice': voice, 'rate': rate, 'text': text, 'words': words}, f, ensure_ascii=False, indent=1)
    if srt: write_sentence_srt(words, text, srt)
    return words

def load_words(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    return d['words'] if isinstance(d, dict) else d

def _srt_t(t):
    ms = int(round(t * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'

def write_sentence_srt(words, text, path):
    """SRT по предложениям (как раньше писал edge-tts CLI) — его читает scene_times() в make_short.py."""
    toks = align(words, text)
    cues, cur = [], []
    for t in toks:
        cur.append(t)
        if re.search(r'[.!?…]["»”)]*$', t['text']):
            cues.append(cur); cur = []
    if cur: cues.append(cur)
    with open(path, 'w', encoding='utf-8') as f:
        for i, c in enumerate(cues, 1):
            f.write(f"{i}\n{_srt_t(c[0]['start'])} --> {_srt_t(c[-1]['end'])}\n{' '.join(t['text'] for t in c)}\n\n")

# ======================================================================
# 2. Слова для показа: выравнивание текста (show) с таймингами (say)
# ======================================================================

VOWELS = set('аеёиоуыэюяaeiouy')

def _syl(s):
    return max(sum(ch in VOWELS for ch in s.lower()), 1) if norm(s) else 0

def _tokens(text):
    """Слова текста; тире и одиночные знаки приклеиваются к предыдущему (как chunks())."""
    out = []
    for w in text.split():
        if out and (w in ('—', '–', '-') or not norm(w)):
            out[-1] += ' ' + w
        else:
            out.append(w)
    return out

def _marks(toks):
    """*слово* или *несколько слов* в тексте — ручной акцент; звёздочки убираются из показа."""
    out, inside = [], False
    for tok in toks:
        lead = re.match(r'[^\w]*', tok).group()
        trail = re.search(r'[^\w]*$', tok).group() if len(lead) < len(tok) else ''
        opn, cls = '*' in lead, '*' in trail
        acc = inside or opn
        if opn: inside = True
        if cls: inside = False
        out.append((tok.replace('*', ''), acc))
    return out

def estimate_words(text, start, end):
    """Без таймингов слов: время по слогам, паузы на запятых/точках (лучше, чем по длине куска)."""
    toks = _tokens(text)
    if not toks: return []
    w = []
    for t in toks:
        pause = 1.2 if re.search(r'[.!?…]["»]*$', t) else 0.6 if re.search(r'[,;:—–]["»]*$', t) else 0
        w.append((_syl(t) + 0.4, pause))
    tot = sum(a + p for a, p in w) - w[-1][1]
    k = (end - start) / max(tot, 1e-6)
    out, t0 = [], start
    for (txt, acc), (a, p) in zip(_marks(toks), w):
        d = {'text': txt, 'start': round(t0, 3), 'end': round(t0 + a * k, 3)}
        if acc: d['accent'] = True
        out.append(d); t0 += (a + p) * k
    return out

def align(timed, text):
    """Слова text получают время из timed (WordBoundary). Цифры вместо слов («60» ↔ «шестьдесят») —
    раскладываются по времени несовпавшего куска по слогам."""
    toks = _tokens(text)
    if not timed: return []
    tn = [norm(t) for t in toks]; wn = [norm(w['text']) for w in timed]
    sm = difflib.SequenceMatcher(None, tn, wn, autojunk=False)
    out = [None] * len(toks)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == 'equal':
            for k in range(i2 - i1):
                out[i1 + k] = (timed[j1 + k]['start'], timed[j1 + k]['end'])
        elif op in ('replace', 'delete'):
            if op == 'replace':
                a, b = timed[j1]['start'], timed[j2 - 1]['end']
            else:  # слова нет в речи — делим промежуток между соседями
                a = timed[j1 - 1]['end'] if j1 > 0 else timed[0]['start']
                b = timed[j1]['start'] if j1 < len(timed) else timed[-1]['end']
                if b - a < 0.08: b = a + 0.08 * (i2 - i1)
            syl = [_syl(toks[i]) + 0.4 for i in range(i1, i2)]
            t = a
            for i, s in zip(range(i1, i2), syl):
                dt = (b - a) * s / sum(syl)
                out[i] = (t, t + dt); t += dt
    res = []
    for (txt, acc), tt in zip(_marks(toks), out):
        d = {'text': txt, 'start': round(tt[0], 3), 'end': round(tt[1], 3)}
        if acc: d['accent'] = True
        res.append(d)
    return res

def srt_cues(path):
    """voice.srt → [(start, end)] по репликам; нет файла — []."""
    import os
    if not os.path.exists(path): return []
    def tt(x): h, mm, rest = x.strip().split(':'); sec, ms = rest.split(','); return int(h) * 3600 + int(mm) * 60 + int(sec) + int(ms) / 1000
    out = []
    for blk in re.split(r'\n\s*\n', open(path, encoding='utf-8').read().strip()):
        ln = blk.strip().splitlines()
        if len(ln) >= 2 and '-->' in ln[1]:
            a, b = ln[1].split(' --> '); out.append((tt(a), tt(b)))
    return out

def scene_words(timed, scenes, cues=None):
    """Слова всех сцен для показа: время — из речи (say), текст — из show (если есть)."""
    # 18.11: whisper (голос VoiceStudio) пишет числа цифрами («1970», «12 262»), а say — словами → align по словам
    # съезжал на целые слова между сценами. Сначала режем распознанное по концам предложений: если число предложений
    # совпадает со сценарием — у каждой сцены свои слова речи, show раскладывается внутри её времени.
    end_re = re.compile(r'[.!?…]["»”)]*$')
    sent_n = [max(1, len(re.findall(r'[.!?…]+(?=["»”)]*(\s|$))', s['say'].strip()))) for s in scenes]
    sents, cur = [], []
    for w in timed:
        cur.append(w)
        if end_re.search(w['text'].strip()): sents.append(cur); cur = []
    if cur: sents.append(cur)
    if cues and len(cues) == sum(sent_n):
        # voice.srt — предложения ровно по сценарию: время сцены = от начала её первого до конца последнего предложения
        out, k = [], 0
        for s, n in zip(scenes, sent_n):
            a, b = cues[k][0], cues[k + n - 1][1]; k += n
            part = [w for w in timed if a - 0.05 <= (w['start'] + w['end']) / 2 <= b + 0.05]
            show = s.get('show') or s['say']
            got = (align([{'text': norm(p['text']) or p['text'], 'start': p['start'], 'end': p['end']} for p in part], show)
                   if part else estimate_words(show, a, b))
            if got: got[0] = dict(got[0], scene_start=True)
            out += got
        return out
    if len(sents) == sum(sent_n):
        out, k = [], 0
        for s, n in zip(scenes, sent_n):
            part = [w for ss in sents[k:k + n] for w in ss]; k += n
            got = align([{'text': norm(p['text']) or p['text'], 'start': p['start'], 'end': p['end']} for p in part],
                        s.get('show') or s['say'])
            if got: got[0] = dict(got[0], scene_start=True)
            out += got
        return out
    say_all = ' '.join(s['say'] for s in scenes)
    said = align(timed, say_all)
    out, k = [], 0
    for s in scenes:
        n = len(_tokens(s['say']))
        part = said[k:k + n]; k += n
        show = s.get('show')
        if show and part:
            # время сцены → слова show (совпадающие — точно, остальные — по слогам)
            part = align([{'text': norm(p['text']) or p['text'], 'start': p['start'], 'end': p['end']} for p in part], show)
        out += part
    return out

# ======================================================================
# 3. Акцентные слова
# ======================================================================

DARK = ('смерт', 'смерт', 'умер', 'умир', 'погиб', 'гибел', 'исчез', 'пропал', 'кров', 'убит', 'убил', 'убий',
        'казн', 'прокля', 'мёртв', 'мертв', 'труп', 'костя', 'кости', 'череп', 'жертв', 'резн', 'чум', 'катастроф',
        'взрыв', 'пожар', 'огон', 'огн', 'пламя', 'горит', 'ад', 'ада', 'аду', 'ужас', 'тайн', 'загад', 'никто',
        'никогда', 'навсегда', 'бесслед', 'войн', 'битв', 'сожж', 'сгорел', 'утонул', 'похорон', 'могил', 'гроб')
NUMW = ('тысяч', 'миллион', 'миллиард', 'сотн', 'сотен', 'полвек', 'век', 'веков', 'столет')

def classify(word, first_in_sentence=False, extra=()):
    """Тип акцента: 'num' (цифры, годы, тысячи), 'dark' (смерть, исчез, огонь…), 'name' (имена/названия), None."""
    t = word.strip('«»"“”()…,.:;!?—– ')
    n = norm(t)
    if not n: return None
    if re.search(r'\d', t) or any(n.startswith(s) for s in NUMW): return 'num'
    for e in extra:
        if n.startswith(norm(e)): return 'dark'
    for s in DARK:
        if (n == s) if len(s) <= 3 else n.startswith(s): return 'dark'
    if not first_in_sentence and len(n) >= 4 and t[:1].isupper() and not t.isupper(): return 'name'
    if word.lstrip().startswith('«') and len(n) >= 3: return 'name'
    return None

RANK = {'manual': 4, 'num': 3, 'dark': 2, 'name': 1}

def auto_accent(words, extra=(), kinds=('num', 'dark', 'name')):
    """Проставляет accent/kind; ручные (*слово*, accent=True) не трогает. extra — свои слова-корни."""
    first = True
    for w in words:
        if w.get('accent') and not w.get('kind'):
            w['kind'] = 'manual'
        elif 'accent' not in w:
            k = classify(w['text'], first, extra)
            if k in kinds: w['accent'], w['kind'] = True, k
        first = bool(re.search(r'[.!?…]["»]*$', w['text']))
    return words

# ======================================================================
# 4. Группы по 2–4 слова (логика chunks() из make_short.py)
# ======================================================================

def group_words(words, max_words=4, max_chars=16, gap=0.45):
    out, cur = [], []
    for w in words:
        if cur:
            txt = ' '.join(x['text'] for x in cur + [w])
            pause = w['start'] - cur[-1]['end'] > gap or w.get('scene_start')   # 18.11: группа не переходит в другую сцену
            if pause or len(cur) >= max_words or len(txt) > max_chars:
                # короткий предлог/союз («в», «за», «ни») не оставляем в конце — переносим к следующему слову
                carry = [cur.pop()] if (not pause and len(cur) > 1 and len(norm(cur[-1]['text'])) <= 2
                                        and not re.search(r'[.!?,:;—]$', cur[-1]['text'])) else []
                out.append(cur); cur = carry
        cur.append(w)
        if re.search(r'[.!?…]["»]*$', w['text']):   # конец предложения — всегда конец группы
            out.append(cur); cur = []
        elif len(cur) >= 2 and re.search(r'[,:;—]["»]*$', w['text']) and len(' '.join(x['text'] for x in cur)) >= 9:
            out.append(cur); cur = []                # запятая/двоеточие — естественный конец группы
    if cur: out.append(cur)
    return out

# ======================================================================
# 5. Шрифты: метрики как в libass (размер = usWinAscent + usWinDescent)
# ======================================================================

_FONTS = None

def _scan():
    global _FONTS
    if _FONTS is not None: return _FONTS
    from fontTools.ttLib import TTFont, TTCollection
    _FONTS = []
    for d in FONT_DIRS:
        for p in sorted(glob.glob(os.path.join(d, '**', '*.*'), recursive=True)):
            if not p.lower().endswith(('.ttf', '.otf', '.ttc')): continue
            try:
                fonts = TTCollection(p, lazy=True).fonts if p.lower().endswith('.ttc') else [TTFont(p, lazy=True)]
            except Exception:
                continue
            for i, f in enumerate(fonts):
                try:
                    nm = {r.nameID: r.toUnicode() for r in f['name'].names if r.nameID in (1, 2, 4, 6, 16, 17)}
                except Exception:
                    continue
                _FONTS.append((p, i, nm))
    return _FONTS

_MET = {}

def metrics(family, bold=False):
    """Метрики шрифта для раскладки: упрощённо, без кернинга. Не нашли файл — грубая оценка."""
    key = (family.lower(), bold)
    if key in _MET: return _MET[key]
    best = None
    for p, i, nm in _scan():
        fams = {nm.get(1, '').lower(), nm.get(16, '').lower(), nm.get(4, '').lower(), nm.get(6, '').lower()}
        if family.lower() not in fams: continue
        sub = (nm.get(17) or nm.get(2) or '').lower()
        score = (2 if ('bold' in sub) == bold else 0) + (1 if 'italic' not in sub else 0) + (1 if p.startswith(FONT_DIRS[0]) else 0)
        if not best or score > best[0]: best = (score, p, i)
    m = None
    if best:
        from fontTools.ttLib import TTFont
        f = TTFont(best[1], fontNumber=best[2])
        os2, upem = f['OS/2'], f['head'].unitsPerEm
        cmap, hmtx = f.getBestCmap(), f['hmtx']
        cap = getattr(os2, 'sCapHeight', 0) or 0
        if not cap and 'glyf' in f and 'H' in (cmap.get(72) or ''):
            g = f['glyf'][cmap[72]]; cap = g.yMax
        m = {'file': best[1], 'upem': upem, 'asc': os2.usWinAscent, 'desc': os2.usWinDescent,
             'cap': cap or upem * 0.7, 'adv': {c: hmtx[g][0] for c, g in cmap.items()},
             'avg': hmtx[cmap.get(1054, cmap.get(79, list(cmap.values())[0]))][0]}
    if not m:
        m = {'file': None, 'upem': 1000, 'asc': 1000, 'desc': 250, 'cap': 700, 'adv': {}, 'avg': 640}
    _MET[key] = m
    return m

def text_w(m, text, fs, spacing=0):
    em = fs * m['upem'] / (m['asc'] + m['desc'])
    return sum(m['adv'].get(ord(c), m['avg']) for c in text) * em / m['upem'] + spacing * len(text)

def fs_for_cap(m, cap_px):
    """Размер ASS, при котором высота заглавных = cap_px (одинаково крупно в любом шрифте)."""
    return cap_px * (m['asc'] + m['desc']) / m['cap']

# ======================================================================
# 6. Пресеты
# ======================================================================

def col(hexrgb):
    h = hexrgb.lstrip('#')
    return f'&H{h[4:6]}{h[2:4]}{h[0:2]}&'.upper()

def alp(a):
    return f'&H{a:02X}&'

GOLD, AMBER, BLOOD, BORDO, BONE = '#FFC24A', '#FFA726', '#E5302A', '#8E1218', '#FFF4E2'

PRESETS = {
    # белый, активное слово — янтарь + мягкий bounce до 110%; акценты: цифры — золото, «смерть/исчез» — кровь
    'amber': dict(font='Montserrat Black', bold=False, upper=True, cap=64, lh=1.8, spacing=1,
                  fill=BONE, bord=7, bordc='#0B0604', shadow=(0, 7, 7, 0x50),
                  act=AMBER, act_scale=110, pre_alpha=0, post=BONE,
                  acc={'num': GOLD, 'dark': BLOOD, 'name': BONE, 'manual': BLOOD}, acc_scale=1.14,
                  appear='pop', badge=('#FFF4E2', BORDO)),
    # активное слово на бордовой плашке (скруглённый прямоугольник \p), плашка «впрыгивает»
    'box': dict(font='Rubik Black', bold=False, upper=True, cap=62, lh=1.78, spacing=1,
                fill='#FFFFFF', bord=6, bordc='#0A0505', shadow=(0, 6, 6, 0x60),
                act='#FFFFFF', act_scale=104, plate='#B3141C', plate_bord=('#1A0204', 4), plate_pad=(22, 16), plate_round=14, plate_tilt=-2,
                pre_alpha=0, post='#FFFFFF',
                acc={'num': GOLD, 'dark': '#FF6B57', 'name': GOLD, 'manual': GOLD}, acc_scale=1.12,
                appear='pop', badge=('#FFFFFF', BORDO)),
    # тёплый белый с огненным свечением (размытый слой обводки), активное слово пульсирует и разгорается
    'ember': dict(font='Unbounded Black', bold=False, upper=True, cap=62, lh=1.8, spacing=2,
                  fill='#FFF0D8', bord=6, bordc='#1E0A02', shadow=(0, 5, 6, 0x60),
                  glow=('#FF6A10', 16, 14, 0xC8), glow_act=0x40,
                  act='#FFD27A', act_scale=108, pulse=True, pre_alpha=0, post='#FFF0D8',
                  acc={'num': GOLD, 'dark': '#FF5A36', 'name': GOLD, 'manual': '#FF5A36'}, acc_scale=1.14,
                  appear='rise', badge=('#FFF0D8', '#5A1006')),
    # «печать»: группа влетает с 135% → 100%, акцентные слова трясутся; жёсткая тень
    'stamp': dict(font='Russo One', bold=False, upper=True, cap=70, lh=1.72, spacing=0,
                  fill='#FFFFFF', bord=8, bordc='#000000', shadow=(7, 8, 0, 0x30),
                  act=AMBER, act_scale=106, pre_alpha=0, post='#FFFFFF',
                  acc={'num': AMBER, 'dark': BLOOD, 'name': '#FFFFFF', 'manual': BLOOD}, acc_scale=1.18, shake=9,
                  appear='stamp', badge=('#FFFFFF', '#000000')),
    # спокойный для серьёзных тем (катастрофы с жертвами): узкий гротеск, без прыжков, ещё не сказанное — приглушённо-серое,
    # плавное появление/исчезание, акценты сдержанные
    'cinema': dict(font='Oswald Bold', bold=False, upper=True, cap=60, lh=1.75, spacing=3,
                   fill='#EFE7DA', bord=4, bordc='#000000', shadow=(0, 4, 12, 0x30),
                   act='#F3CD80', act_scale=100, pre_alpha=0, pre='#A39A8F', post='#EFE7DA',
                   acc={'num': '#F3CD80', 'dark': '#D2554A', 'name': '#F3CD80', 'manual': '#D2554A'}, acc_scale=1.06,
                   appear='fade', fade=(160, 160), badge=('#EFE7DA', '#2A1A12')),
}

# ======================================================================
# 7. Сборка ASS
# ======================================================================

def ass_time(t):
    cs = int(round(max(t, 0) * 100)); h, cs = divmod(cs, 360000); m, cs = divmod(cs, 6000); s, cs = divmod(cs, 100)
    return f'{h}:{m:02d}:{s:02d}.{cs:02d}'

def _esc(s):
    return s.replace('\\', '/').replace('{', '(').replace('}', ')')

def _layout(group, P, m, fs, maxw):
    """Раскладка группы на 1–2 строки; возвращает (lines[[(word, x, size, w)]], масштаб)."""
    items = []
    for w in group:
        t = w['text'].upper() if P['upper'] else w['text']
        f = fs * (P['acc_scale'] if w.get('accent') else 1.0)
        items.append((w, t, f, text_w(m, t, f, P['spacing'])))
    # пробел + запас на «раздувание» активного слова (act_scale), чтобы соседи не слипались
    grow = max(P['act_scale'] * 1.02, 106 if P['appear'] == 'pop' else 100) / 100 - 1
    base_sp = max(text_w(m, ' ', fs) * 1.3, fs * 0.16)
    def gap(a, b): return base_sp + grow * (a[3] + b[3]) / 2
    def width(seq): return sum(x[3] for x in seq) + sum(gap(seq[i], seq[i + 1]) for i in range(len(seq) - 1))
    sp = gap
    lines = [items]
    if width(items) > maxw and len(items) > 1:
        best = min(range(1, len(items)), key=lambda k: max(width(items[:k]), width(items[k:])))
        lines = [items[:best], items[best:]]
    k = min(1.0, maxw / max(width(l) for l in lines))
    return lines, sp, k

def _plate(w, h, r):
    """Скруглённый прямоугольник для \\p1 с центром в (0,0)."""
    x0, y0, x1, y1 = 0, 0, w, h   # libass выравнивает рисунок по рамке от (0,0): отрицательные координаты сдвигают его
    c = r * 0.45
    f = lambda v: f'{v:.0f}'
    return (f'm {f(x0 + r)} {f(y0)} l {f(x1 - r)} {f(y0)} b {f(x1 - c)} {f(y0)} {f(x1)} {f(y0 + c)} {f(x1)} {f(y0 + r)} '
            f'l {f(x1)} {f(y1 - r)} b {f(x1)} {f(y1 - c)} {f(x1 - c)} {f(y1)} {f(x1 - r)} {f(y1)} '
            f'l {f(x0 + r)} {f(y1)} b {f(x0 + c)} {f(y1)} {f(x0)} {f(y1 - c)} {f(x0)} {f(y1 - r)} '
            f'l {f(x0)} {f(y0 + r)} b {f(x0)} {f(y0 + c)} {f(x0 + c)} {f(y0)} {f(x0 + r)} {f(y0)}')

RUBRIC_SECONDS = 5.0   # рубрика сверху видна только в начале ролика (решение пользователя 18.11)


def build_ass(words, W=1080, H=1920, style='amber', rubric=None, start_after=None, *, font=None, cy=None,
              cx=None, maxw=None, max_words=4, max_chars=16, extra_accents=(), auto=True, hold=0.45):
    """words: [{text, start, end, accent?}] → текст .ass.
    Зона текста: центр чуть ниже середины (cy≈0.6H), нижние 25% и правые ~150px свободны под интерфейс YouTube."""
    P = dict(PRESETS[style]) if isinstance(style, str) else dict(style)
    if font: P['font'] = font
    m = metrics(P['font'], P['bold'])
    fs = fs_for_cap(m, P['cap'] * H / 1920)
    cx = cx if cx is not None else W * 0.482            # 520 при 1080: справа шире поле (кнопки YouTube)
    maxw = maxw or 2 * (cx - W * 0.11)                  # 1080 → ~800 px: от x=120 до x=920
    cy = cy if cy is not None else H * 0.60             # центр блока ≈ y=1152 (низ блока выше 75% высоты)
    words = [dict(w) for w in words]
    if auto: auto_accent(words, extra_accents)
    if start_after is not None:
        words = [w for w in words if w['end'] > start_after + 0.05]
        for w in words: w['start'] = max(w['start'], start_after)
    groups = group_words(words, max_words, max_chars)
    # в группе — не больше одного акцента (самый «весомый»), иначе акцент перестаёт работать
    for g in groups:
        acc = [w for w in g if w.get('accent')]
        if len(acc) > 1:
            keep = max(acc, key=lambda w: RANK.get(w.get('kind'), 4))
            for w in acc:
                if w is not keep: w['accent'] = False

    asc_r, desc_r = m['asc'] / (m['asc'] + m['desc']), m['desc'] / (m['asc'] + m['desc'])
    capr = m['cap'] / (m['asc'] + m['desc'])
    ev = []
    def add(layer, a, b, tags, text):
        if b - a >= 0.01:
            ev.append(f'Dialogue: {layer},{ass_time(a)},{ass_time(b)},W,,0,0,0,,{{{tags}}}{text}')

    for gi, g in enumerate(groups):
        gs = g[0]['start']
        nxt = groups[gi + 1][0]['start'] if gi + 1 < len(groups) else None
        ge = g[-1]['end'] + hold
        if nxt is not None and (ge > nxt or nxt - ge < 0.25): ge = nxt
        lines, sp, k = _layout(g, P, m, fs, maxw)
        n = len(lines)
        pitch = P['cap'] * H / 1920 * P['lh'] * k
        top_cap = cy - ((n - 1) * pitch + P['cap'] * H / 1920 * k) / 2
        placed = []
        for li, line in enumerate(lines):
            base = top_cap + P['cap'] * H / 1920 * k + li * pitch
            lw = (sum(x[3] for x in line) + sum(sp(line[i], line[i + 1]) for i in range(len(line) - 1))) * k
            x = cx - lw / 2
            for li2, (w, t, f, tw) in enumerate(line):
                f2, tw2 = f * k, tw * k
                y = base + f2 * (desc_r - asc_r) / 2          # центр «коробки» libass при \an5
                placed.append((w, t, f2, x + tw2 / 2, y, tw2, base))
                if li2 + 1 < len(line): x += tw2 + sp(line[li2], line[li2 + 1]) * k
        fade_in = P.get('fade', (0, 0))[0]
        fade_out = P.get('fade', (0, 0))[1] if (nxt is None or nxt - ge > 0.05) else 0
        for wi, (w, t, f, x, y, tw, base) in enumerate(placed):
            ws = max(w['start'], gs) if wi else gs
            we = placed[wi + 1][0]['start'] if wi + 1 < len(placed) else ge
            we = min(max(we, ws + 0.05), ge)
            kind = w.get('kind') if w.get('accent') else None
            fillc = P['acc'][kind] if kind else P['fill']
            slices = [('pre', gs, ws), ('act', ws, we), ('post', we, ge)]
            for state, a, b in slices:
                if b - a < 0.01: continue
                first, last = abs(a - gs) < 1e-6, abs(b - ge) < 1e-6
                c = fillc
                if state == 'act' and not kind: c = P['act']
                if state == 'post' and not kind: c = P['post']
                if state == 'pre' and not kind and P.get('pre'): c = P['pre']
                al = P['pre_alpha'] if state == 'pre' else 0
                anim = ''
                if first:
                    ap = P['appear']
                    if ap == 'pop': anim += r'\fscx70\fscy70\t(0,90,\fscx106\fscy106)\t(90,170,\fscx100\fscy100)'
                    elif ap == 'stamp': anim += r'\fscx138\fscy138\t(0,110,0.6,\fscx100\fscy100)'
                    elif ap == 'rise': anim += r'\fscx92\fscy92\alpha&HFF&\t(0,140,\fscx100\fscy100\alpha&H00&)'
                if state == 'act' and P['act_scale'] != 100:
                    s = P['act_scale'] * (1.02 if kind else 1)
                    if P.get('pulse'):
                        anim += rf'\t(0,110,\fscx{s + 6:.0f}\fscy{s + 6:.0f})\t(110,260,\fscx{s:.0f}\fscy{s:.0f})'
                    elif first and P['appear'] == 'pop':
                        anim += rf'\t(170,250,\fscx{s:.0f}\fscy{s:.0f})'
                    else:
                        anim += rf'\fscx100\fscy100\t(0,80,\fscx{s + 4:.0f}\fscy{s + 4:.0f})\t(80,180,\fscx{s:.0f}\fscy{s:.0f})'
                elif state == 'post' and P['act_scale'] != 100:
                    anim += rf'\fscx{P["act_scale"]}\fscy{P["act_scale"]}\t(0,100,\fscx100\fscy100)'
                fad = ''
                if (first and fade_in) or (last and fade_out):
                    fad = rf'\fad({fade_in if first else 0},{fade_out if last else 0})'
                common = rf'\an5\fs{f:.1f}\fsp{P["spacing"]}{fad}'
                bd = P['bord'] + (2 if kind == 'dark' else 0)   # красное на огне/закате тонет — толще обводка
                txt = _esc(t)
                # дрожание акцентного слова (stamp): первые ~160 мс — 4 коротких кадра со сдвигом
                jit = [(0, 0)]
                if state == 'act' and kind and P.get('shake'):
                    q = P['shake']; jit = [(q, -q * 0.4), (-q, q * 0.3), (q * 0.6, q * 0.5), (-q * 0.4, -q * 0.3), (0, 0)]
                steps = [(a + i * 0.04, a + (i + 1) * 0.04 if i < len(jit) - 1 else b) for i in range(len(jit))]
                for (dx, dy), (sa, sb) in zip(jit, steps):
                    if sb - sa < 0.01: continue
                    a_anim = anim if sa == a else (anim if not anim.startswith(r'\fscx70') else '')
                    pos = rf'\pos({x + dx:.1f},{y + dy:.1f})'
                    # тень
                    sdx, sdy, sbl, sal = P['shadow']
                    sh_a = min(255, sal + (255 - sal) * al // 255)
                    add(0, sa, sb, rf'{common}\pos({x + dx + sdx:.1f},{y + dy + sdy:.1f})\bord{bd + 2}\shad0'
                                   rf'\blur{sbl}\1c&H000000&\3c&H000000&\1a{alp(sh_a)}\3a{alp(sh_a)}{a_anim}', txt)
                    # свечение
                    if P.get('glow'):
                        gc, gb, gbl, ga = P['glow']
                        if state == 'act': ga = P.get('glow_act', ga)
                        if kind and state != 'act': ga = max(0x70, ga - 0x40)
                        ga = min(255, ga + (255 - ga) * al // 255)
                        add(1, sa, sb, rf'{common}{pos}\bord{gb}\shad0\blur{gbl}\1a&HFF&\3c{col(gc)}\3a{alp(ga)}{a_anim}', txt)
                    # плашка активного слова
                    if P.get('plate') and state == 'act':
                        px, py = P['plate_pad']
                        capp = f * capr
                        pw, ph = tw + 2 * px, capp + 2 * py
                        pcy = base * 1 + 0 if False else (y - f * (desc_r - asc_r) / 2) - capp / 2
                        pl = (rf'\an5\pos({x + dx:.1f},{pcy + dy:.1f})\bord{P.get('plate_bord', ('#000000', 0))[1]}\3c{col(P.get('plate_bord', ('#000000', 0))[0])}\shad0\blur0.6\1c{col(P["plate"])}\frz{P["plate_tilt"]}'
                              rf'\fscx80\fscy80\t(0,90,\fscx106\fscy106)\t(90,170,\fscx100\fscy100)\p1')
                        add(2, sa, sb, pl if sa == a else pl.replace(r'\fscx80\fscy80', ''), _plate(pw, ph, P['plate_round']) + r'{\p0}')
                    # сам текст
                    add(3, sa, sb, rf'{common}{pos}\bord{bd}\shad0\blur0.8\1c{col(c)}\3c{col(P["bordc"])}'
                                   rf'\1a{alp(al)}\3a{alp(al)}{a_anim}', txt)

    badge = ''
    if rubric:
        bt, bb = P['badge']
        ra = start_after or 0
        # 18.11 (просьба пользователя): рубрика только в начале — RUBRIC_SECONDS, въезд сверху и схлопывание, дальше кадр чистый
        dur = int(RUBRIC_SECONDS * 1000)
        bx, by = W / 2, H * 0.078
        badge = (f'Dialogue: 4,{ass_time(ra)},{ass_time(ra + RUBRIC_SECONDS)},Badge,,0,0,0,,'
                 rf'{{\an8\move({bx:.0f},{by - 70:.0f},{bx:.0f},{by:.0f},0,380)\1c{col(bt)}\3c{col(bb)}\4c{col(bb)}'
                 rf'\fad(260,520)\fscx92\t(0,380,\fscx100)\t({dur - 650},{dur},\fscy0\fscx118\blur6)}}{_esc(rubric)}')
    bfs = fs_for_cap(m, 34 * H / 1920)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: W,{P['font']},{fs:.0f},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,{-1 if P['bold'] else 0},0,0,0,100,100,0,0,1,0,0,5,0,0,0,204
Style: Badge,{P['font']},{bfs:.0f},&H00FFFFFF,&H00FFFFFF,&H001A1AB4,&H001A1AB4,{-1 if P['bold'] else 0},0,0,0,100,100,3,0,3,14,0,8,60,60,150,204

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    return head + '\n'.join(ev + ([badge] if badge else [])) + '\n'

def ass_filter(ass_rel, fontsdir=None):
    """Фильтр ffmpeg; пути только относительные (cwd = папка ролика) — «C:» в фильтре ass ломается."""
    return f'ass={ass_rel}' + (f':fontsdir={fontsdir}' if fontsdir else '')

# ======================================================================
# 8. CLI: tts / burn
# ======================================================================

def burn(video, words_json, out, style='amber', font=None, fontsdir=None, crf=20):
    """Burn word-highlighted captions into a video. words_json: [{text, start, end}]."""
    import json as _j
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
                            '-of', 'json', video], capture_output=True, text=True)
    st = _j.loads(probe.stdout)['streams'][0]
    W, H = int(st['width']), int(st['height'])
    words = load_words(words_json)
    ass = build_ass(words, W, H, style, font=font)
    out_abs = os.path.abspath(out)
    work = os.path.dirname(out_abs) or '.'
    os.makedirs(work, exist_ok=True)
    ass_name = os.path.splitext(os.path.basename(out_abs))[0] + '.ass'
    with open(os.path.join(work, ass_name), 'w', encoding='utf-8-sig') as f: f.write(ass)
    fd = os.path.relpath(fontsdir, work).replace('\\', '/') if fontsdir else None
    cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-i', os.path.abspath(video), '-vf', ass_filter(ass_name, fd),
           '-c:v', 'libx264', '-preset', 'fast', '-crf', str(crf), '-pix_fmt', 'yuv420p', '-c:a', 'copy', out_abs]
    r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode: raise RuntimeError(r.stderr[-800:])
    return out

if __name__ == '__main__':
    a = sys.argv[1:]
    def opt(name, default=None):
        if name in a:
            i = a.index(name); v = a[i + 1]; del a[i:i + 2]; return v
        return default
    if a and a[0] == 'tts':
        voice, rate, srt = opt('--voice', 'ru-RU-DmitryNeural'), opt('--rate', '+40%'), opt('--srt')
        text = open(a[1], encoding='utf-8').read()
        w = tts(text, a[2], a[3], srt=srt, voice=voice, rate=rate)
        print(f'{len(w)} слов, {w[-1]["end"]:.2f} с')
    elif a and a[0] == 'burn':
        style, font, fd = opt('--style', 'amber'), opt('--font'), opt('--fontsdir')
        print(burn(a[1], a[2], a[3], style, font, fd))
    else:
        print(__doc__)
