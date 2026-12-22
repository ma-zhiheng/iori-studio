<div align="center">

<img src="iori/static/mark.svg" width="58" alt="Iori Studio" />

# Iori Studio

**A local piano arranger with an AI agent for passage-by-passage revisions**

[简体中文](README.md) &nbsp;·&nbsp; English &nbsp;·&nbsp; [Installation](docs/install.md) &nbsp;·&nbsp; [Architecture](docs/architecture.md) &nbsp;·&nbsp; [Evaluation](docs/evaluation.md)

[![Studio checks](https://github.com/ma-zhiheng/iori-studio/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/ma-zhiheng/iori-studio/actions/workflows/test.yml)
[![Python 3.11–3.13](https://img.shields.io/badge/Python-3.11%E2%80%933.13-15554e?style=flat&labelColor=25332f)](docs/install.md)
[![MusicXML](https://img.shields.io/badge/Score-MusicXML-b27b48?style=flat&labelColor=25332f)](docs/engrave.md)

[![Kawaikunai · Yuika · Piano arrangement by iori](iori/static/showcase/performance.webp)](https://www.bilibili.com/video/BV15bmUzeEms/)

[**▶ Watch on Bilibili**](https://www.bilibili.com/video/BV15bmUzeEms/)　 ·　 [**iori’s piano arrangement website**](https://iori-piano.expert-hen-2833.chatgpt.site/)　 ·　 [**Five-page score · PDF**](https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf)

</div>

## Kawaikunai　·　かわいくない

While arranging this ending theme from *Ranma ½*, I kept returning to the same eight bars. I wanted to soften the bass and shorten the leaps without touching the melody I had just corrected. I built Iori Studio around that edit. Select a passage, listen to both versions, then choose what stays.

<p align="center">
  <a href="https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf"><img src="iori/static/showcase/score-1.png" alt="Kawaikunai · 1 / 5" width="48%"></a>
  &nbsp;
  <a href="https://iori-piano.expert-hen-2833.chatgpt.site/Kawaikunai_iori.pdf"><img src="iori/static/showcase/score-2.png" alt="Kawaikunai · 2 / 5" width="48%"></a>
</p>

*Music by Yuika　/　Piano arrangement by iori　/　Pages 1 and 2. Click either page to read the full score.*

The published score and simulated Blender performance predate the app. They grew out of repeated listening and manual corrections that informed the design of the editor.

## Run locally

Use 64-bit Python 3.11–3.13. The first launch creates an isolated environment and downloads dependencies. The editor is currently in Simplified Chinese.

**Windows** · [Download the ZIP](https://github.com/ma-zhiheng/iori-studio/archive/refs/heads/main.zip), extract it and double-click `start.bat`.

**macOS / Linux**

```sh
git clone https://github.com/ma-zhiheng/iori-studio.git
cd iori-studio
sh start.sh
```

The browser opens at [127.0.0.1:8787](http://127.0.0.1:8787). You can arrange, edit and export offline. The interface is in Chinese. Click **本地规则** in the toolbar to choose a mode.

| Mode | Getting started |
| --- | --- |
| Local rules · 本地规则 | Try “left hand velocity −12” in bar two. No model needed. |
| Local model · 本机 AI | [Install llama.cpp and a GGUF model](docs/local-ai.md), then run `start-local-ai.bat` or `sh start.sh --local-ai`. |
| Your provider · 外部 API | Enter a Chat Completions endpoint, model ID and key. Provider charges may apply. |

## Revise eight bars

1. **Import** a recording or MIDI file. To work on an existing piano arrangement, open its MIDI under **我的乐谱**. Supply aligned stems or install the [optional local models](docs/stems.md) to study individual instruments.
2. **Arrange** for two or four hands. Set difficulty, reach and texture density. Add a MIDI or MusicXML reference, or [pair a song with its piano arrangement](docs/pairs.md).
3. **Audition** a change. Select the chorus and ask for a quieter left hand. Switch between A and B, jump to the changed notes in the piano roll, and select a note on the engraved page. Accepting the proposal creates a revision.
4. **Publish** scores and individual parts as PDF or MusicXML, plus MIDI and MP3. Preview a few bars or export the full piece as a 1080p piano roll, a Blender performance or an editable `.blend` scene.

<details>
<summary><strong>Try a four-bar edit without a recording or API key</strong></summary>

After the first launch, run `.venv\Scripts\python.exe -m iori.walkthrough` on Windows or `.venv/bin/python -m iori.walkthrough` on macOS and Linux.

Select the left hand in bar two. The editor rejects an attempt to alter the right hand and another to extend the passage. The corrected proposal softens four notes and shortens each by a quarter of a beat. Add `--json` to inspect each request and result.

A local script supplies the model replies. The editor does the actual score inspection, validation and revision. [Testing a live provider](docs/agent.md#用自己的模型做小规模验证)

</details>

### What changed when I asked for a softer left hand?

Bars 25–32 of the working score contain 103 left-hand attacks and 76 right-hand attacks. In one run, the local model chose a velocity change of −10. When I specified −12, each of those 103 notes dropped by exactly 12. Both previews left every other note and the original revision untouched.

[Follow the edit through the code](docs/first-edit.md) · [Rules vs. a local model](docs/model-evaluation.md) · [Session notes](docs/verification.md)

## What a reference changes

A verse and a chorus can both use broken chords with very different rhythms. Iori stores short onset patterns by section, along with octave doubling, phrase fills and bass motion. When scoring a new chorus, the arranger retrieves a pattern and voices it using the **new song’s harmony**.

| Experiment | Comparison | Observed result |
| --- | --- | --- |
| [Accompaniment rhythm](docs/evaluation.md) | Pooled patterns vs. section-specific retrieval | 304 vs. 704 exact two-beat matches out of 960 |
| [Lead transcription](docs/stems.md) | Full mix vs. a supplied vocal stem | Onset and pitch F1 of 0.534 vs. 0.692 on *Kawaikunai* |

The first test uses synthetic pieces with known section labels. The second uses 612 reviewed notes from one development song and a 100 ms tolerance. Neither measures the musical quality of an arrangement.

## Engineering notes

[Architecture](docs/architecture.md) · [Agent protocol](docs/agent.md) · [Voicing](docs/arrange.md) · [Reference index](docs/references.md) · [Editor](docs/editor.md) · [Notation](docs/engrave.md) · [Rendering](docs/render.md) · [Verification](docs/verification.md)

The detailed engineering notes are in Chinese. Run the following commands in the activated environment at the repository root. Browser module tests require Node.js 22.7+.

```sh
python -m pip install pytest
python -m pytest -q
python -m iori.agent_eval
python -m iori.evaluate
node --test tests/editor.mjs tests/drafts.mjs tests/provider.mjs
```

**Scope and privacy** · Fixed tempo, 4/4 and a sixteenth-note grid. Dense mixes and rubato require review. Scans need optical music recognition before import. Back up `local/` before updating. Optional model calls can include instructions, preferences, summaries and notes within the selection. Sharing previous comments is opt-in. Recordings and full reference scores stay local. Only use material you have permission to process and share.
