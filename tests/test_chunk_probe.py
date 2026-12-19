"""Independent contract checks for the experimental chunk splitter."""

import random

import pytest

from tools.probe_chunking import split_chunks


def assert_preserved(text, chunks, max_chars=4096, max_sentences=3):
    assert isinstance(chunks, list)
    assert "".join(chunk["text"] for chunk in chunks) == text
    cursor = 0
    for chunk in chunks:
        assert {"start", "end", "text", "sentences"} <= chunk.keys()
        assert type(chunk["start"]) is int
        assert type(chunk["end"]) is int
        assert chunk["start"] == cursor
        assert chunk["end"] > chunk["start"]
        assert chunk["text"] == text[chunk["start"] : chunk["end"]]
        assert 1 <= len(chunk["text"]) <= max_chars
        assert type(chunk["sentences"]) is int
        assert 0 <= chunk["sentences"] <= max_sentences
        if chunk["text"].strip():
            assert chunk["sentences"] >= 1
        cursor = chunk["end"]
    assert cursor == len(text)


def assert_expected(text, pieces, counts, **kwargs):
    chunks = split_chunks(text, **kwargs)
    assert_preserved(text, chunks, **kwargs)
    assert [chunk["text"] for chunk in chunks] == pieces
    assert [chunk["sentences"] for chunk in chunks] == counts


def test_empty_input():
    assert split_chunks("") == []


@pytest.mark.parametrize("ending", list("。．！？!?"))
def test_each_fixed_terminator(ending):
    sentences = [letter + ending for letter in "abcd"]
    assert_expected("".join(sentences), ["".join(sentences[:3]), sentences[3]], [3, 1])


def test_ascii_period_is_not_a_terminator():
    assert_expected("a.b.c.d.", ["a.b.c.d."], [1], max_sentences=1)


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_sentence_limit(limit):
    sentences = [f"文{number}。" for number in range(7)]
    pieces = ["".join(sentences[i : i + limit]) for i in range(0, 7, limit)]
    counts = [min(limit, 7 - i) for i in range(0, 7, limit)]
    assert_expected("".join(sentences), pieces, counts, max_sentences=limit)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_line_endings_count_as_sentence_ends(newline):
    text = newline.join(["one", "two", "three"])
    assert_expected(text, [text], [3])


@pytest.mark.parametrize("spacing", ["\n", "\r\n", " \n\t", "  ", "\n\n"])
def test_whitespace_after_a_terminator_does_not_add_sentences(spacing):
    text = spacing.join(["一。", "二。", "三。"])
    assert_expected(text, [text], [3])


def test_trailing_newline_does_not_add_sentence():
    assert_expected("one。\r\n", ["one。\r\n"], [1])


@pytest.mark.parametrize("size", [1, 7, 4095, 4096, 4097, 8192, 8193])
def test_long_single_sentence_and_default_character_boundary(size):
    text = "あ" * size
    pieces = [text[i : i + 4096] for i in range(0, size, 4096)]
    assert_expected(text, pieces, [1] * len(pieces))


def test_character_boundary_and_sentence_end_coincide():
    assert_expected("abc。de。", ["abc。", "de。"], [1, 1], max_chars=4)


def test_long_sentence_fragments_obey_single_sentence_limit():
    assert_expected("abcdef。xy。", ["abcd", "ef。", "xy。"], [1, 1, 1], max_chars=4, max_sentences=1)


def test_unicode_offsets_are_python_character_offsets():
    text = "😀𠮷e\u0301猫🐈"
    assert_expected(text, ["😀𠮷", "e\u0301", "猫🐈"], [1, 1, 1], max_chars=2)


@pytest.mark.parametrize("text", [" ", "\t\r\n  \n", " " * 9000])
def test_whitespace_only_is_preserved_and_bounded(text):
    assert_preserved(text, split_chunks(text, max_chars=5), max_chars=5)


@pytest.mark.parametrize("max_chars", [1, 2, 3, 4, 8])
def test_crlf_is_preserved_even_when_a_character_boundary_crosses_it(max_chars):
    text = "A。\r\nB\r\n\r\nC。 \t\r\nD"
    assert_preserved(text, split_chunks(text, max_chars=max_chars), max_chars=max_chars)


@pytest.mark.parametrize("value", [0, -1, True, False, 1.0, 2.5, "4", None])
def test_invalid_character_limit_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        split_chunks("abc", max_chars=value)


@pytest.mark.parametrize("value", [0, -1, 4, True, False, 1.0, 2.5, "2", None])
def test_invalid_sentence_limit_is_rejected(value):
    with pytest.raises((TypeError, ValueError)):
        split_chunks("abc", max_sentences=value)


def test_invalid_limits_are_rejected_even_for_empty_input():
    with pytest.raises((TypeError, ValueError)):
        split_chunks("", max_chars=0)
    with pytest.raises((TypeError, ValueError)):
        split_chunks("", max_sentences=4)


def test_random_inputs_preserve_positions_and_limits():
    rng = random.Random(63001)
    alphabet = "ab猫😀𠮷e\u0301。．！？!?., \t\r\n#*`"
    for _ in range(250):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(350)))
        max_chars = rng.randrange(1, 40)
        max_sentences = rng.randrange(1, 4)
        chunks = split_chunks(text, max_chars=max_chars, max_sentences=max_sentences)
        assert_preserved(text, chunks, max_chars, max_sentences)
        assert chunks == split_chunks(text, max_chars=max_chars, max_sentences=max_sentences)


def test_random_unambiguous_sentences_have_independent_expected_counts():
    rng = random.Random(63002)
    for _ in range(60):
        sentences = ["x" * rng.randrange(1, 8) + rng.choice("。．！？!?") for _ in range(rng.randrange(1, 40))]
        limit = rng.randrange(1, 4)
        pieces = ["".join(sentences[i : i + limit]) for i in range(0, len(sentences), limit)]
        counts = [min(limit, len(sentences) - i) for i in range(0, len(sentences), limit)]
        assert_expected("".join(sentences), pieces, counts, max_sentences=limit)


def test_timeout_attempts_obey_experiment_launch_limit(tmp_path, monkeypatch):
    """A timed-out worker consumed an attempt; do not start another one."""
    import subprocess

    from tools import probe_chunking
    from unfold import sandbox

    class TimeoutBox:
        attempts = 0

        def run_worker(self, request, timeout):
            self.attempts += 1
            raise subprocess.TimeoutExpired("synthetic-worker", timeout)

        def close(self):
            pass

    (tmp_path / "unfold").mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "chunk_probe_worker.py").write_text("", encoding="utf-8")
    box = TimeoutBox()
    monkeypatch.setattr(probe_chunking, "ROOT", tmp_path)
    monkeypatch.setattr(sandbox, "open_box", lambda directory: (box, "mock"))
    monkeypatch.setattr(probe_chunking.subprocess, "check_output", lambda *args, **kwargs: "test-commit")
    _, report = probe_chunking.experiment(rounds=1, max_launches=1)
    assert box.attempts == 1
    assert report["launches"] == 1
    assert report["status"] == "partial"
    assert all(row["status"] != "complete" for row in report["rows"])
