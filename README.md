# Math, Out Loud

A math reader for blind and low-vision STEM students that **checks its own speech**. It turns a LaTeX equation into spoken words, listens to its own audio, and compares what it heard with the equation before the student hears it.

Built for the TensorTonic × Gradium Voice Challenge (theme: "Say it right"), using Gradium's streaming text-to-speech and speech-to-text.

> **Status: in progress.** The reading pipeline and the word check are built and tested. The retry step, the receipt and the evaluation are not built yet, so the results below are offline ones, with no audio accuracy numbers yet. See [Status](#status).

---

## Why

A sighted student sees the difference between these two equations at a glance:

| Equation | Read aloud without care |
|---|---|
| √x + 1 = 3 | "the square root of x plus one equals three" |
| √(x + 1) = 3 | "the square root of x plus one equals three" |

A student who relies on audio hears the same sentence for both. The first has the solution x = 4, the second x = 8. Nothing in the audio tells them which one the textbook meant.

Screen readers and text-to-speech voices have two separate ways to get math wrong:

1. **The words are ambiguous.** The sentence is spoken perfectly, and it still fits two different equations.
2. **The voice misreads.** A symbol is dropped, a letter is swapped for one that sounds alike (b and d, m and n), or a word goes missing at the end of the clip.

In both cases the student has no way to notice. They cannot glance back at the page. This project is built around that: the reader should catch its own mistakes, and say so when it cannot be sure.

## What

Given a LaTeX equation, the reader returns one of three outcomes:

| Outcome | Meaning | Example |
|---|---|---|
| **OK** | Spoken, heard back, and matched to the source | `\frac{x+1}{y} = 2` |
| **FLAGGED** | The notation has more than one meaning, so the reader says so and does not guess | `a/bc`, `\sin x^2` |
| **UNSUPPORTED** | Outside the notation this reader covers, with a clear message | `\lim_{x \to 0} x`, matrices |

### What it covers

Six kinds of notation, plus Greek letters and common functions (sin, cos, tan, sec, csc, cot, log, ln, exp):

- fractions
- powers
- roots
- subscripts
- nested brackets
- sums and integrals with limits

### Three rules it never breaks

1. **Never drop or reorder a symbol.** Every number, letter and operator in the source must appear in the spoken form exactly once. A check enforces this and stops the reading if it fails.
2. **Never guess at ambiguous notation.** `a/bc` could be a/(bc) or (a/b)c. The reader flags it.
3. **Never pretend.** Notation it does not handle gets an "unsupported" message, not a best effort.

### What the spoken form sounds like

The reader adds short spoken cues that mark where a fraction, root or exponent starts and ends, with a brief pause before each closing cue. Pairs that sound identical in plain speech become different sentences:

| LaTeX | Plain speech | With cues |
|---|---|---|
| `\sqrt{x} + 1 = 3` | the square root of x plus one equals three | the square root of x, **end root**, plus one equals three |
| `\sqrt{x+1} = 3` | the square root of x plus one equals three | the square root of x plus one, **end root**, equals three |
| `x + \frac{1}{y} = 2` | x plus one over y equals two | x plus **the fraction with numerator** one **and denominator** y, **end fraction**, equals two |
| `\frac{x+1}{y} = 2` | x plus one over y equals two | **the fraction with numerator** x plus one **and denominator** y, **end fraction**, equals two |

A closing cue is left out when nothing follows it, so `\sum_{k=1}^{n} k^2` is simply "the sum from k equals one to n of k squared".

Why words and not only pauses: the transcriber returns words without timings, so a pause cannot be checked. A word can.

## How

```mermaid
flowchart TD
    A[LaTeX equation] --> B[Convert to MathML<br/>4 conversion checks]
    B -->|fails a check| U[UNSUPPORTED or<br/>CONVERSION FAILED]
    B --> C[Build structure tree<br/>pair brackets, attach limits]
    C --> D{Ambiguous<br/>notation?}
    D -->|yes| F[FLAGGED<br/>no guessed reading]
    D -->|no| E[Spoken form<br/>cues + pauses<br/>coverage check]
    E --> G[Gradium streaming<br/>text-to-speech]
    G --> H[Gradium<br/>speech-to-text]
    H --> I{Words match<br/>the source?}
    I -->|yes| J[Play audio<br/>+ printed receipt]
    I -->|no| K[Retry ladder]
    K --> G

    classDef planned stroke-dasharray: 5 5
    class J,K planned
```

Dashed boxes are planned and not built yet.

### Step by step

**1. Convert, and distrust the conversion.** `latex2mathml` turns LaTeX into MathML. Four checks then run on the result (`conversion.py`):

| Check | Catches |
|---|---|
| No converter error | Failed or partial conversions |
| Element whitelist | MathML elements the reader has no rule for |
| Leaf round trip | A symbol that was dropped, added, split or reordered |
| Structure counts | A fraction, root or script that was flattened away |

The whitelist is not a fixed list. It was built from what the converter actually produced on a probe set of equations (`run_probe.py`, `mathml_whitelist.json`).

**2. Build one structure tree.** MathML is flat in places where meaning needs structure. `tree.py` pairs brackets into groups and attaches limits and bodies to sums and integrals. For example, `\frac{x+1}{y} = 2` becomes:

```
ROW(FRAC(num=ROW(x + 1), den=y) = 2)
```

Every later step reads this tree and nothing else.

**3. Flag what cannot be decided.** Seven rules look for notation with more than one reading (`tree.py`, `find_flags`):

| Rule | Example | The two readings |
|---|---|---|
| Function power scope | `\sin x^2` | sin(x²) or (sin x)² |
| Inverse or reciprocal | `f^{-1}(x)` | inverse function or 1/f(x) |
| Slash then juxtaposition | `a/bc` | a/(bc) or (a/b)c |
| Undeclared application | `f(x+1)` | function call or f times (x+1) |
| Function argument extent | `\sin ab` | sin(ab) or sin(a)·b |
| Sum body extent | `\sum a_i + b` | b inside or outside the sum |
| Mixed number | `2\frac{1}{2}` | two and a half, or two times a half |

A caller can declare letters as functions or variables, which resolves the fourth case without guessing.

**4. Write the spoken form.** `speech.py` walks the tree and produces spoken tokens. Each token remembers which part of the tree it came from, so a wrong word can later be traced to a fraction, a root or a limit. A coverage check confirms every symbol in the tree is spoken exactly once.

**5. Speak, listen, compare.** `gradium_client.py` sends the text to Gradium's streaming text-to-speech, then sends the audio to Gradium's speech-to-text. `checker.py` compares the transcript with the expected words and reports what is missing, extra or changed. The check is strict on purpose: it forgives case, punctuation and digits written as numerals, and nothing else.

**6. Retry, then report (planned).** When the check fails, a retry ladder will try alternative phrasing, then stronger cues and longer pauses, then slower speech. Every reading will end with a printed receipt: the equation, what was sent, what was heard, the verdict, and the Gradium session IDs.

## How the self-check works

The reader checks itself at four points. The first three need no audio; the fourth is the round trip through Gradium.

| # | Check | Question it answers | Where |
|---|---|---|---|
| 1 | Conversion checks | Did the LaTeX survive conversion with every symbol and structure intact? | `conversion.py` |
| 2 | Ambiguity flags | Does this notation have exactly one meaning? | `tree.py` |
| 3 | Coverage check | Does the spoken form say every symbol exactly once? | `speech.py` |
| 4 | Word check | Did the voice actually say those words? | `checker.py` |

The word check is the round trip:

1. The spoken form is sent to Gradium text-to-speech, which returns audio.
2. That same audio is sent to Gradium speech-to-text, which returns a transcript.
3. The transcript is compared, word by word, with the words the reader meant to say.
4. Any difference is reported as missing, extra or changed.

A real example from development. The reader sent "x squared plus one, all over two." and, on one run, the transcript came back as:

```
expected: x squared plus one all over two
heard:    x squared plus one all over
check:    missing: 'two'
```

A listener would have heard a fraction with no denominator. On four later runs of the same sentence the transcript was complete, so this is an occasional miss, and catching occasional misses is the reason the check runs on every reading.

Two design choices keep the check honest:

- **It is strict.** It forgives case, punctuation and digits written as numerals. It does not forgive sound-alikes such as "why" for "y"; those are reported and counted.
- **It checks words, so the words carry the structure.** Checks 1 to 3 guarantee the spoken form is complete and unambiguous. Check 4 confirms the audio matches the spoken form. Together they link the audio back to the equation.

What the check cannot tell: whether a mismatch came from the voice or from the transcriber. Both are reported the same way, and the hand-labelled sample in the evaluation is there to measure how often the transcriber is the one at fault.

## Results on the 25 development equations

These are offline results: they measure the reading pipeline, with no audio. **Audio pass rates on these equations have not been run yet.** Reproduce with `.venv/bin/python run_dataset.py`.

| Measure | Result |
|---|---|
| Outcome matches the expected one (OK, FLAGGED or UNSUPPORTED) | 25 of 25 |
| Read aloud (OK) | 20 |
| Flagged as ambiguous | 2 |
| Rejected as unsupported | 3 |
| Groups of different equations that get identical words in plain speech | 5 groups (11 equations) |
| Groups that get identical words with cues | 0 |

The last two rows are the main result so far. In plain speech, 11 of the 20 readable equations cannot be told apart from at least one other equation in the set:

| Sound identical in plain speech | Shared plain reading |
|---|---|
| `\frac{x^2+1}{2}`, `x^2 + 1/2`, `(x^2+1)/2` | x squared plus one over two |
| `\sqrt{x+1} = 3`, `\sqrt{x} + 1 = 3` | the square root of x plus one equals three |
| `(x+1)^2 = 9`, `x + 1^2 = 9` | x plus one squared equals nine |
| `\frac{x+1}{y} = 2`, `x + \frac{1}{y} = 2` | x plus one over y equals two |
| `f(x+1) = f(x) + 2`, `f(x) + 1 = f(x+2)` | f of x plus one equals f of x plus two |

With cues, all 20 get a distinct reading.

How to read these numbers:

- The set was written to include look-alike pairs, so 11 of 20 is not an estimate of how common the problem is in textbooks.
- The reader was developed against these 25 equations, so 25 of 25 shows the rules are consistent with the set, not that they generalise. The locked test set is for that.
- The expected spoken forms in the file were produced by the reader and are being reviewed by hand, so "matches the approved wording" is not reported as a result.

## Try it

Everything below runs offline and costs no credits.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q          # 40 tests
.venv/bin/python run_dataset.py        # the results table above
```

```python
from reader import read

reading = read(r"\sqrt{x} + 1 = 3")       # style "C" (with cues) is the default
print(reading.status)                      # OK
print(reading.text)                        # the text that would be sent to Gradium

print(read("a/bc").status)                 # FLAGGED
print(read("a/bc").message)                # it is unclear how much of what follows the slash is divided
```

The full round trip, with the mock client standing in for Gradium:

```python
from call_log import CallLog
from checker import check_words
from gradium_client import MockGradiumClient      # swap for GradiumClient to go live
from reader import read
from speech import expected_words

client = MockGradiumClient(CallLog())
reading = read(r"\frac{x+1}{y} = 2")
clip = client.speak_stream(reading.text, "any-voice-id")
heard = client.transcribe(clip.wav)
print(check_words(expected_words(reading.tokens), heard.text).report())   # MATCH
```

`MockGradiumClient` has the same methods as the real client and makes no network calls, so the whole pipeline can be developed without spending credits. For live speech, use `GradiumClient`, a real voice ID, and a Gradium API key in the `GRADIUM_API_KEY` environment variable. Each live call is written to `gradium_calls.jsonl` and counted against the budget limit.

## What is in the repo

| File | Purpose |
|---|---|
| `latex_tokens.py` | Splits LaTeX into tokens; rejects commands outside the scope |
| `conversion.py` | LaTeX to MathML, with the four checks |
| `tree.py` | The structure tree and the ambiguity flags |
| `speech.py` | Spoken forms (plain and with cues) and the coverage check |
| `reader.py` | One call from LaTeX to a checked spoken form |
| `checker.py` | Compares a transcript with the expected words |
| `gradium_client.py` | Gradium text-to-speech and speech-to-text, plus a mock client |
| `call_log.py` | A log of every API call and a credit budget guard |
| `dataset.py`, `dataset_dev.txt` | The development equations and their loader |
| `run_dataset.py` | Offline results on a dataset |
| `run_probe.py`, `probe_report.json` | The conversion probe and its results |
| `test_core.py` | 40 offline tests |

## How it will be evaluated

Three configurations are compared on the same equations:

| Config | What is sent to the voice |
|---|---|
| A | The raw LaTeX |
| B | Plain spoken words, no cues |
| C | Spoken words with cues and pauses, plus the retry ladder |

- Equations are split into a development set and a test set. The test set is locked and never tuned on.
- Results are reported per notation type, as a first-attempt pass rate and an after-retry pass rate.
- About 30 readings are also labelled by hand, to measure how often the automatic check agrees with a person.

The development set currently has 25 equations, including look-alike pairs such as the two square-root equations above.

## Status

| Part | State |
|---|---|
| Conversion and its four checks | Built, tested |
| Structure tree and seven flag rules | Built, tested |
| Spoken forms with cues and pauses | Built, tested; wording under review |
| Gradium client, mock client, call log, budget guard | Built; confirmed against the live API |
| Word check | Built, tested on real transcripts |
| Development dataset | 25 equations |
| Structure check on the transcript | Planned |
| Retry ladder | Planned |
| Printed receipt | Planned |
| A / B / C evaluation and test set | Planned |

## Limitations

- **No audio accuracy results yet.** The results above are offline; the spoken evaluation has not been run.
- **Narrow scope.** Six notation types. No matrices, limits, vectors, accents, derivatives in fraction form, or multi-line equations.
- **English only.**
- **The check is only as good as the transcriber.** A transcription mistake can fail a correct reading, and the transcriber returns no confidence scores or word timings.
- **Pauses are not verifiable.** They help the listener, but the check cannot hear them.
- **The spoken wording is our own.** It is modelled on established math-speech conventions but has not been checked against a published specification or tested with blind or low-vision students.
- **No comparison with MathCAT yet.** It is the established open-source math-speech engine; it could not be installed in the contest environment. A comparison is planned future work.
