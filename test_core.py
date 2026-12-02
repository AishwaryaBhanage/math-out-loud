"""Zero-credit tests. Run with: .venv/bin/python -m pytest -q"""
import pytest

import conversion
from call_log import BudgetExceeded, CallLog
from conversion import convert
from gradium_client import GradiumError, MockGradiumClient
from latex_tokens import UnsupportedLatex, expected_leaves, tokenize


def leaves(latex):
    return expected_leaves(tokenize(latex))


# -- tokeniser -----------------------------------------------------------

def test_commands_are_single_tokens():
    assert [t.text for t in tokenize(r"\sin\alpha+\sum")] == ["\\sin", "\\alpha", "+", "\\sum"]


def test_decimal_is_one_number():
    assert leaves("2.5x") == ["2.5", "x"]


def test_superscript_before_subscript_is_reordered():
    assert leaves("x^2_i") == leaves("x_i^2") == ["x", "i", "2"]


def test_root_index_brackets_are_structure():
    assert leaves(r"\sqrt[3]{x}") == ["3", "x"]


def test_unknown_command_is_unsupported():
    with pytest.raises(UnsupportedLatex):
        leaves(r"\foo{x}")


# -- conversion checks must be able to fail ------------------------------

def fake_converter(monkeypatch, mathml):
    monkeypatch.setattr(conversion.latex2mathml.converter, "convert", lambda _: mathml)


def test_dropped_symbol_is_caught(monkeypatch):
    fake_converter(monkeypatch, "<math><mrow><mi>x</mi><mo>+</mo></mrow></math>")
    result = convert("x+1")
    assert result.status == "CONVERSION_FAILED" and "leaf round trip" in result.message


def test_split_number_is_caught(monkeypatch):
    fake_converter(monkeypatch, "<math><mrow><mn>1</mn><mn>2</mn></mrow></math>")
    assert convert("12").status == "CONVERSION_FAILED"


def test_flattened_fraction_is_caught(monkeypatch):
    fake_converter(monkeypatch, "<math><mrow><mi>a</mi><mi>b</mi></mrow></math>")
    result = convert(r"\frac{a}{b}")
    assert result.status == "CONVERSION_FAILED" and "structure counts" in result.message


def test_merror_is_caught(monkeypatch):
    fake_converter(monkeypatch, "<math><merror><mi>x</mi></merror></math>")
    assert convert("x").status == "CONVERSION_FAILED"


def test_invisible_operators_are_ignored(monkeypatch):
    fake_converter(monkeypatch,
                   "<math><mrow><mi>sin</mi><mo>&#x2061;</mo><mi>x</mi></mrow></math>")
    assert convert(r"\sin x").status == "OK"


def test_tag_outside_whitelist_is_unsupported():
    assert convert(r"\frac{a}{b}", whitelist={"math", "mrow", "mi"}).status == "UNSUPPORTED"


def test_real_conversion_passes():
    assert convert(r"\left(\frac{a}{b}\right)^{n-1}").status == "OK"


# -- call log and budget guard -------------------------------------------

def test_guard_refuses_over_budget(tmp_path):
    log = CallLog(tmp_path / "calls.jsonl", budget_limit=100)
    log.record(purpose="t", kind="tts_rest", text="x" * 90, chars=90, credits=90)
    with pytest.raises(BudgetExceeded):
        log.check(20, "next call")
    log.check(10, "fits")


def test_total_survives_restart_and_ignores_mock(tmp_path):
    path = tmp_path / "calls.jsonl"
    log = CallLog(path)
    log.record(purpose="t", kind="tts_rest", credits=40)
    log.record(purpose="t", kind="tts_rest", credits=999, live=False)
    assert CallLog(path).total == 40


# -- mock client ---------------------------------------------------------

def test_mock_round_trip_logs_session_ids(tmp_path):
    log = CallLog(tmp_path / "calls.jsonl")
    client = MockGradiumClient(log)
    clip = client.speak_stream('x squared <break time="0.3s" /> plus one', "voice")
    transcript = client.transcribe(clip)
    assert transcript.text == "x squared plus one"
    assert clip.first_audio_s is not None and clip.seconds > 0
    assert [e["session_id"] for e in log.entries()] == ["mock-0001", "mock-0002"]
    assert log.total == 0


def test_mock_can_mishear_and_fail(tmp_path):
    log = CallLog(tmp_path / "calls.jsonl")
    client = MockGradiumClient(log, mishear=lambda t: t.replace("b", "d"), fail_next=1)
    with pytest.raises(GradiumError):
        client.speak_rest("a plus b", "voice")
    assert client.transcribe(client.speak_rest("a plus b", "voice")).text == "a plus d"


# -- tree, flags and spoken forms ----------------------------------------

from reader import read
from speech import expected_words
from tree import build_tree, show


def tree_of(latex):
    return build_tree(convert(latex).root)


def words(latex, style, **kwargs):
    reading = read(latex, style, **kwargs)
    assert reading.status == "OK", reading.message
    return " ".join(expected_words(reading.tokens))


def test_power_on_closing_bracket_belongs_to_the_group():
    assert show(tree_of("(a+b)^2")) == "POW(base=GROUP((body=ROW(a + b)), exp=2)"


def test_sum_gets_limits_and_body():
    assert show(tree_of(r"\sum_{i=1}^{n} a_i")) == \
        "BIGOP∑(body=SUB(base=a, sub=i), lower=ROW(i = 1), upper=n)"


@pytest.mark.parametrize("latex, rule", [
    (r"\sin x^2", "function_power_scope"), (r"f^{-1}(x)", "inverse_or_reciprocal"),
    ("a/bc", "slash_juxtaposition"), ("f(x+1)", "undeclared_application"),
    (r"\sin ab", "function_argument_extent"), (r"\sum_{i=1}^n a_i + b", "sum_body_extent"),
    (r"2\frac{1}{2}", "mixed_number"),
])
def test_flag_patterns(latex, rule):
    reading = read(latex)
    assert reading.status == "FLAGGED" and rule in [f.rule for f in reading.flags]
    assert reading.tokens == []          # flagged notation gets no guessed reading


def test_declared_function_is_not_flagged():
    assert words("f(x+1)", "C", functions={"f"}) == "f of open parenthesis x plus one close parenthesis"


def test_unflagged_lookalikes():
    assert words(r"\sin^2 x", "C") == "sine squared of x"
    assert words("x^{-1}", "B") == "x to the power negative one"


def test_style_b_has_no_cues_and_style_c_does():
    assert words(r"\frac{x^2+1}{2}", "B") == "x squared plus one over two"
    assert words(r"\frac{x^2+1}{2}", "C") == \
        "the fraction with numerator x squared plus one and denominator two"


def test_sums_and_integrals_are_spoken():
    assert words(r"\int_0^1 x^2 \, dx", "C") == \
        "the integral from zero to one of x squared with respect to x"
    assert words(r"\sum_{k=0}^{\infty} \frac{x^k}{k!}", "B") == \
        "the sum from k equals zero to infinity of x to the power k over k factorial"


@pytest.mark.parametrize("one, other", [
    (r"\sqrt{x}+1=3", r"\sqrt{x+1}=3"), (r"x+\frac{1}{y}=2", r"\frac{x+1}{y}=2"),
    (r"x^n+1=y", r"x^{n+1}=y"), ("x^2+1/2=y", "(x^2+1)/2=y"),
])
def test_style_c_tells_lookalike_pairs_apart(one, other):
    assert words(one, "C") != words(other, "C")
    assert words(one, "B") == words(other, "B")      # which is why B is only a baseline


def test_closing_cue_is_kept_inside_and_dropped_at_the_very_end():
    assert words(r"\sqrt{x}+1", "C") == "the square root of x end root plus one"
    assert words(r"1+\sqrt{x}", "C") == "one plus the square root of x"


def test_times_before_a_bracket():
    assert words("2(x+3)", "C") == "two times open parenthesis x plus three close parenthesis"


def test_breaks_only_in_style_c():
    assert "<break" in read(r"\frac{a+b}{2}", "C").text
    assert "<break" not in read(r"\frac{a+b}{2}", "B").text


def test_coverage_check_catches_a_dropped_symbol():
    from speech import CoverageError, check_coverage, to_spoken
    tree = tree_of("x+1")
    tokens = to_spoken(tree, "B")
    with pytest.raises(CoverageError):
        check_coverage(tree, tokens[:-1])


# -- word check ----------------------------------------------------------

from checker import check_words, normalize


def test_real_transcripts_from_the_notebook():
    expected = "x squared plus one all over two".split()
    assert check_words(expected, "x squared plus one all over two.").ok       # 2 Dec, sessions F6DOlM2TOYA etc.
    dropped = check_words(expected, "x squared plus one all over")            # 28 Nov, session HHQx62-offM
    assert not dropped.ok and dropped.differences == [("missing", ["two"], [])]


def test_digits_are_spelled_out_but_soundalikes_are_not_forgiven():
    assert normalize("X^2 + 1, over 2.5") == "x two one over two point five".split()
    wrong = check_words(["y", "plus", "b"], "why plus d")
    assert [d[0] for d in wrong.differences] == ["changed", "changed"]


def test_expected_words_from_the_reader_match_themselves():
    reading = read(r"\frac{x+1}{y} = 2", "C")
    from speech import speech_text
    assert check_words(expected_words(reading.tokens), speech_text(reading.tokens, breaks=False)).ok
    # if the voice ever read a break tag aloud, the check would catch it
    assert not check_words(expected_words(reading.tokens), reading.text).ok
