"""Regression coverage for retired inference features, including legacy stores."""
import json
import sqlite3

import pytest

from cyrene.plugins.builtin.cyrene_memory import short_term


def test_compression_stores_facts_without_emotion_scores(monkeypatch, tmp_path):
    monkeypatch.setattr(short_term, '_SHORT_TERM_FILE', tmp_path / 'short_term.json')
    monkeypatch.setattr(short_term, '_STATS_DB_PATH', '')
    short_term._store_compressed_memories(
        '[fact] user loves a happy keyboard\n[emotion] user feels stressed'
    )
    entries = short_term.load_entries()
    assert len(entries) == 1
    assert entries[0]['type'] == 'fact'
    assert 'emotional_valence' not in entries[0]


def test_old_score_neither_leaks_nor_preserves_expired_memory(monkeypatch, tmp_path):
    path = tmp_path / 'short_term.json'
    monkeypatch.setattr(short_term, '_SHORT_TERM_FILE', path)
    path.write_text(json.dumps([
        {'content': 'old conversation', 'type': 'pattern', 'last_mentioned': '2000-01-01',
         'emotional_valence': 5, 'source': 'legacy'},
        {'content': 'user preference', 'type': 'preference', 'last_mentioned': '2000-01-01'},
    ]))
    assert 'emotional_valence' not in short_term.load_entries()[0]
    assert short_term.load_entries()[0]['source'] == 'legacy'
    short_term.clear_old_entries()
    assert [e['content'] for e in short_term.load_entries()] == ['user preference']


@pytest.mark.asyncio
async def test_memory_statistics_have_no_emotion_dependency(tmp_path):
    from cyrene.platform import database
    path = str(tmp_path / 'stats.db')
    await database.init_db(path)
    database.record_memory_touch_sync(path, day='2026-11-11', is_new=True)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT memory_new, memory_mentions FROM daily_stats WHERE day='2026-11-11'").fetchone() == (1, 1)
        assert not {'emotion_sum', 'emotion_count'} & {r[1] for r in conn.execute('PRAGMA table_info(daily_stats)')}
