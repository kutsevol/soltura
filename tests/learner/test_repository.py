from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from soltura.learner import repository
from soltura.learner.models import (
    ErrorKind,
    IdentityProvider,
    KnowledgeType,
    Learner,
    LearnerIdentity,
    LearnerLexeme,
    Lexeme,
    LexemeOrigin,
    LexemeStatus,
    Rating,
    ReviewLog,
    ReviewSource,
    UnitKind,
)
from soltura.learner.repository import (
    BandCounts,
    JournalError,
    count_due_cards,
    get_card_progress,
    get_due_cards,
    get_errors_for_entries,
    get_journal_entries,
    get_latest_placement_run,
    get_lemmas_in_rank_window,
    get_lexemes_by_lemmas,
    get_or_create_learner,
    get_or_create_learner_by_identity,
    get_recent_titles,
    get_vocabulary_bands,
    mark_lemmas_known,
    save_journal_entry,
    save_placement_run,
    save_reading_text,
)
from tests.factories import LexemeFactory, MemoryCardFactory

NOW = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)


async def test_get_or_create_learner_returns_the_same_row(session: AsyncSession) -> None:
    first = await get_or_create_learner(session, telegram_user_id=4242)
    second = await get_or_create_learner(session, telegram_user_id=4242)

    assert first.id is not None
    assert second.id == first.id


async def test_a_google_subject_gets_one_learner_and_another_subject_another(
    session: AsyncSession,
) -> None:
    google = IdentityProvider.GOOGLE
    first = await get_or_create_learner_by_identity(session, google, "sub-1", "ana@example.com")
    again = await get_or_create_learner_by_identity(session, google, "sub-1", "ana@example.com")
    other = await get_or_create_learner_by_identity(session, google, "sub-2", "bo@example.com")

    assert first.id is not None
    assert again.id == first.id
    assert other.id != first.id
    assert first.telegram_user_id is None


async def test_a_google_sign_in_keeps_the_latest_email(session: AsyncSession) -> None:
    google = IdentityProvider.GOOGLE
    await get_or_create_learner_by_identity(session, google, "sub-1", "ana@example.com")
    await get_or_create_learner_by_identity(session, google, "sub-1", "ana@new.example.com")

    emails = await session.execute(select(col(LearnerIdentity.email)))
    assert list(emails.scalars()) == ["ana@new.example.com"]


async def test_a_sign_in_that_loses_the_race_takes_the_winners_learner(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    google = IdentityProvider.GOOGLE
    winner = await get_or_create_learner_by_identity(session, google, "sub-1", "ana@example.com")
    real_lookup = repository._identity
    misses = [None]

    async def lookup_that_misses_once(*args: Any) -> LearnerIdentity | None:
        # The first lookup runs before the winner commits, so it finds nothing.
        return misses.pop() if misses else await real_lookup(*args)

    monkeypatch.setattr(repository, "_identity", lookup_that_misses_once)
    loser = await get_or_create_learner_by_identity(session, google, "sub-1", "ana@example.com")

    learners = await session.execute(select(col(Learner.id)))
    assert loser.id == winner.id
    assert list(learners.scalars()) == [winner.id]


async def test_get_lexemes_by_lemmas_skips_unknown_lemmas(
    session: AsyncSession, lexemes: list[Lexeme]
) -> None:
    found = await get_lexemes_by_lemmas(session, ["ser", "aunque", "zzz", "ser"])

    assert sorted(lexeme.lemma for lexeme in found) == ["aunque", "ser"]


async def test_get_due_cards_returns_only_the_learners_due_cards_oldest_first(
    session: AsyncSession, learner: Learner, other_learner: Learner, lexemes: list[Lexeme]
) -> None:
    ser, estar, aunque = lexemes
    older = MemoryCardFactory.build(
        learner_id=learner.id,
        lexeme_id=estar.id,
        knowledge_type=KnowledgeType.RECALL,
        due=NOW - timedelta(days=2),
    )
    newer = MemoryCardFactory.build(
        learner_id=learner.id,
        lexeme_id=ser.id,
        knowledge_type=KnowledgeType.RECOGNIZE,
        due=NOW - timedelta(hours=1),
    )
    not_yet_due = MemoryCardFactory.build(
        learner_id=learner.id,
        lexeme_id=aunque.id,
        knowledge_type=KnowledgeType.RECOGNIZE,
        due=NOW + timedelta(minutes=1),
    )
    someone_elses = MemoryCardFactory.build(
        learner_id=other_learner.id,
        lexeme_id=ser.id,
        knowledge_type=KnowledgeType.RECOGNIZE,
        due=NOW - timedelta(days=5),
    )
    session.add_all([older, newer, not_yet_due, someone_elses])
    await session.flush()

    assert learner.id is not None
    due = await get_due_cards(
        session, learner_id=learner.id, now=NOW, limit=10, unit_kind=UnitKind.WORD
    )

    assert [card.id for card in due] == [older.id, newer.id]


async def test_get_vocabulary_bands_counts_the_learners_words_per_band(
    session: AsyncSession, learner: Learner, vocabulary_words: None
) -> None:
    assert learner.id is not None

    bands = await get_vocabulary_bands(
        session, learner.id, [(1, 250), (251, 500), (501, 10_000), (20_000, 30_000)]
    )

    # Names, words the seed never ranked and another learner's words count nowhere.
    assert bands == [
        BandCounts(total=3, known=1, learning=1),
        BandCounts(total=1, known=1, learning=0),
        BandCounts(total=1, known=0, learning=0),
        BandCounts(total=0, known=0, learning=0),
    ]


async def test_get_due_cards_stops_at_the_limit(
    session: AsyncSession, learner: Learner, lexemes: list[Lexeme]
) -> None:
    session.add_all(
        MemoryCardFactory.build(
            learner_id=learner.id,
            lexeme_id=lexeme.id,
            knowledge_type=KnowledgeType.RECOGNIZE,
            due=NOW - timedelta(days=index),
        )
        for index, lexeme in enumerate(lexemes, start=1)
    )
    await session.flush()

    assert learner.id is not None
    due = await get_due_cards(
        session, learner_id=learner.id, now=NOW, limit=2, unit_kind=UnitKind.WORD
    )

    assert len(due) == 2


async def test_due_cards_are_asked_for_by_unit_kind(
    session: AsyncSession, learner: Learner, lexemes: list[Lexeme]
) -> None:
    word = MemoryCardFactory.build(
        learner_id=learner.id,
        lexeme_id=lexemes[0].id,
        knowledge_type=KnowledgeType.RECOGNIZE,
        due=NOW - timedelta(days=1),
    )
    conjugation = MemoryCardFactory.build(
        learner_id=learner.id,
        unit_kind=UnitKind.CONJUGATION,
        unit_key="tener|preterite|ellos",
        lexeme_id=None,
        knowledge_type=KnowledgeType.RECALL,
        due=NOW - timedelta(days=2),
    )
    session.add_all([word, conjugation])
    await session.flush()

    assert learner.id is not None
    words = await get_due_cards(
        session, learner_id=learner.id, now=NOW, limit=10, unit_kind=UnitKind.WORD
    )
    conjugations = await get_due_cards(
        session, learner_id=learner.id, now=NOW, limit=10, unit_kind=UnitKind.CONJUGATION
    )

    assert [card.id for card in words] == [word.id]
    assert [card.id for card in conjugations] == [conjugation.id]
    assert await count_due_cards(session, learner.id, NOW, UnitKind.WORD) == 1
    assert await count_due_cards(session, learner.id, NOW, UnitKind.CONJUGATION) == 1
    assert await count_due_cards(session, learner.id, NOW, UnitKind.GRAMMAR) == 0


async def test_the_latest_placement_run_is_the_learners_newest(
    session: AsyncSession, learner: Learner, other_learner: Learner
) -> None:
    assert learner.id is not None and other_learner.id is not None
    bands = [{"band": 0, "max_rank": 250, "correct": 5, "total": 5}]
    await save_placement_run(session, learner.id, 0, bands)
    newest = await save_placement_run(session, learner.id, 250, bands)
    await save_placement_run(session, other_learner.id, 500, bands)

    latest = await get_latest_placement_run(session, learner.id)

    assert latest is not None
    assert (latest.id, latest.known_rank, latest.bands) == (newest.id, 250, bands)


async def test_a_learner_without_a_placement_run_has_none(
    session: AsyncSession, learner: Learner
) -> None:
    assert learner.id is not None

    assert await get_latest_placement_run(session, learner.id) is None


async def test_recent_titles_are_the_learners_newest_first_and_limited(
    session: AsyncSession, learner: Learner, other_learner: Learner
) -> None:
    assert learner.id is not None and other_learner.id is not None
    for title in ("uno", "dos", "tres"):
        await save_reading_text(session, learner.id, None, title)
    await save_reading_text(session, other_learner.id, None, "ajeno")

    assert await get_recent_titles(session, learner.id, 2) == ["tres", "dos"]


async def test_marking_lemmas_known_leaves_words_already_in_the_model_alone(
    session: AsyncSession, learner: Learner, lexemes: list[Lexeme]
) -> None:
    assert learner.id is not None
    ser, estar, _ = lexemes
    assert estar.id is not None
    session.add(
        LearnerLexeme(
            learner_id=learner.id,
            lexeme_id=estar.id,
            status=LexemeStatus.LEARNING,
            origin=LexemeOrigin.READING,
        )
    )
    await session.flush()

    await mark_lemmas_known(session, learner.id, ["ser", "estar", "zzz"])
    await mark_lemmas_known(session, learner.id, ["ser"])

    rows = (
        await session.execute(
            select(Lexeme.lemma, LearnerLexeme.status)
            .join(LearnerLexeme, col(LearnerLexeme.lexeme_id) == col(Lexeme.id))
            .where(col(LearnerLexeme.learner_id) == learner.id)
        )
    ).all()
    assert dict(rows) == {"ser": LexemeStatus.KNOWN, "estar": LexemeStatus.LEARNING}


async def test_card_progress_counts_the_answers_of_each_card_of_one_kind(
    session: AsyncSession, learner: Learner, other_learner: Learner
) -> None:
    assert learner.id is not None and other_learner.id is not None
    answered, untouched, theirs = (
        MemoryCardFactory.build(
            learner_id=learner_id,
            unit_kind=UnitKind.GRAMMAR,
            unit_key=key,
            lexeme_id=None,
            knowledge_type=KnowledgeType.RECALL,
            stability=stability,
            due=datetime(2026, 11, 5, tzinfo=UTC),
        )
        for learner_id, key, stability in (
            (learner.id, "ser_estar|e1", 9.5),
            (learner.id, "ser_estar|e2", None),
            (other_learner.id, "ser_estar|e1", 30.0),
        )
    )
    word = MemoryCardFactory.build(
        learner_id=learner.id, unit_kind=UnitKind.WORD, unit_key="7", lexeme_id=None
    )
    session.add_all([answered, untouched, theirs, word])
    await session.flush()
    assert answered.id is not None and theirs.id is not None
    session.add_all(
        ReviewLog(
            card_id=card_id,
            rating=rating,
            source=ReviewSource.GRAMMAR,
            reviewed_at=datetime(2026, 11, 5, tzinfo=UTC),
        )
        for card_id, rating in (
            (answered.id, Rating.GOOD),
            (answered.id, Rating.HARD),
            (answered.id, Rating.AGAIN),
            (answered.id, Rating.EASY),
            (theirs.id, Rating.GOOD),
        )
    )
    await session.flush()

    progress = await get_card_progress(session, learner.id, UnitKind.GRAMMAR)

    assert [(card.unit_key, card.stability, card.answers, card.right) for card in progress] == [
        ("ser_estar|e1", 9.5, 4, 2),
        ("ser_estar|e2", None, 0, 0),
    ]


async def test_journal_entries_come_back_newest_first_with_their_errors(
    session: AsyncSession, learner: Learner, other_learner: Learner
) -> None:
    assert learner.id is not None and other_learner.id is not None
    older = await save_journal_entry(
        session, learner.id, None, "Yo soy cansado.", "Estoy cansado.", []
    )
    newer = await save_journal_entry(
        session,
        learner.id,
        "Una nota al vecino",
        "Yo soy cansado y tengo hambre.",
        "Estoy cansado y tengo hambre.",
        [
            JournalError(ErrorKind.GRAMMAR, "ser_estar", "soy cansado", "estoy cansado", "estado"),
            JournalError(ErrorKind.SPELLING, None, "hambe", "hambre", "буква"),
        ],
    )
    await save_journal_entry(session, other_learner.id, None, "Hola", "Hola", [])

    entries = await get_journal_entries(session, learner.id, limit=10)
    errors = await get_errors_for_entries(session, [entry.id for entry in entries if entry.id])

    assert [entry.id for entry in entries] == [newer.id, older.id]
    assert [(error.kind, error.unit_id, error.original) for error in errors[newer.id or 0]] == [
        (ErrorKind.GRAMMAR, "ser_estar", "soy cansado"),
        (ErrorKind.SPELLING, None, "hambe"),
    ]
    assert older.id not in errors


async def test_journal_entries_are_limited(session: AsyncSession, learner: Learner) -> None:
    assert learner.id is not None
    for text in ("uno", "dos", "tres"):
        await save_journal_entry(session, learner.id, None, text, text, [])

    entries = await get_journal_entries(session, learner.id, limit=2)

    assert [entry.body for entry in entries] == ["tres", "dos"]


async def test_the_rank_window_holds_the_ranks_after_the_first_up_to_the_second_of_the_parts(
    session: AsyncSession,
) -> None:
    session.add_all(
        [
            LexemeFactory.build(lemma="antes", frequency_rank=250, pos="NOUN"),
            LexemeFactory.build(lemma="primera", frequency_rank=251, pos="NOUN"),
            LexemeFactory.build(lemma="ultima", frequency_rank=550, pos="VERB"),
            LexemeFactory.build(lemma="despues", frequency_rank=551, pos="NOUN"),
            LexemeFactory.build(lemma="sobre", frequency_rank=300, pos="ADP"),
        ]
    )
    await session.flush()

    window = await get_lemmas_in_rank_window(session, 250, 550, ("NOUN", "VERB"))

    assert sorted(window) == [("primera", "NOUN"), ("ultima", "VERB")]
    assert await get_lemmas_in_rank_window(session, 5000, 5300, ("NOUN",)) == []


async def test_a_card_cannot_be_saved_without_a_unit_key(
    session: AsyncSession, learner: Learner, lexemes: list[Lexeme]
) -> None:
    assert learner.id is not None and lexemes[0].id is not None
    card = MemoryCardFactory.build(
        learner_id=learner.id, lexeme_id=lexemes[0].id, unit_key=None, unit_kind=UnitKind.WORD
    )
    session.add(card)

    with pytest.raises(IntegrityError):
        await session.flush()
