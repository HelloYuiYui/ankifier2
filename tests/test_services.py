"""Every connector is faked. These pin decisions whose regression would be
invisible: the deck, the note type, a failed audio still creating a card, and a
duplicate being a skip rather than an error.
"""

import re

import pytest

from ankifier import services
from ankifier.models import Sense
from ankifier.schemas import CardDraft, ClozeText, GenerateRow
from ankifier.settings import Settings


@pytest.fixture
def settings(tmp_path):
	return Settings(
		_env_file=None,
		ai_key="test-key",
		eleven_labs_key="test-key",
		audio_dir=tmp_path / "audio",
	)


class FakeAnki:
	"""Records what would have been sent to AnkiConnect."""

	def __init__(self, *, connected=True, fail_with=None):
		self.connected, self.fail_with = connected, fail_with
		self.decks, self.media, self.notes = [], [], []
		# The collection: which decks exist, which first fields are taken, and
		# what each findNotes query returns.
		self.existing_decks = ["French::Vocabulary", "French::Grammar"]
		self.taken = set()
		self.found = {}
		self.asked, self.queries = [], []

	def check_connection(self):
		return self.connected

	def ensure_deck(self, deck):
		self.decks.append(deck)

	def store_media_file(self, filename, path):
		self.media.append(filename)

	def _add(self, kind, **kw):
		if self.fail_with:
			raise self.fail_with
		self.notes.append({"type": kind, **kw})
		return len(self.notes)

	def add_cloze_note(self, **kw):
		return self._add("Cloze", **kw)

	def add_basic_note(self, **kw):
		return self._add("Basic", **kw)

	def deck_names(self):
		return list(self.existing_decks)

	def can_add_notes(self, notes):
		self.asked.extend(notes)
		return [next(iter(n["fields"].values())) not in self.taken for n in notes]

	def find_notes(self, query):
		self.queries.append(query)
		return self.found.get(query, [])


@pytest.fixture
def anki(monkeypatch):
	fake = FakeAnki()
	for name in (
		"check_connection",
		"ensure_deck",
		"store_media_file",
		"add_cloze_note",
		"add_basic_note",
		"deck_names",
		"can_add_notes",
		"find_notes",
	):
		monkeypatch.setattr(services, name, getattr(fake, name))
	return fake


@pytest.fixture
def tts(monkeypatch):
	"""Fake TTS that records calls and writes a plausible file."""
	calls = []

	def fake_tts(client, text, path, **kw):
		calls.append(text)
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_bytes(b"ID3fake")
		return str(path)

	monkeypatch.setattr(services, "tts", fake_tts)
	monkeypatch.setattr(services, "_elevenlabs_client", lambda: object())
	return calls


def draft(**overrides) -> CardDraft:
	base = dict(
		id="a#1",
		source_id="a",
		kind="generated",
		word="manger",
		sentence="Je mange une pomme",
		cloze_sentence="Je {{c1::mange::eat}} une pomme",
		translation="I eat an apple",
	)
	return CardDraft(**{**base, **overrides})


# ---------------------------------------------------------------------------
# Cloze preview
# ---------------------------------------------------------------------------
def test_render_cloze_is_batched_and_keeps_ids():
	results = services.render_cloze(
		[
			ClozeText(id="x", text="Je [[mange:eat]] ici"),
			ClozeText(id="y", text="rien ici"),
		]
	)
	assert [r.id for r in results] == ["x", "y"]
	assert results[0].plain == "Je mange ici"
	assert results[0].cloze == "Je {{c1::mange::eat}} ici"
	assert results[1].plain == results[1].cloze == "rien ici"


def test_render_cloze_positional_mode_does_not_split_on_the_colon():
	"""as-is cards take hints from Mistral, so a colon is just text."""
	(result,) = services.render_cloze(
		[ClozeText(id="x", text="Je [[mange:eat]] ici", inline_hints=False)]
	)
	assert result.plain == "Je mange:eat ici"


# ---------------------------------------------------------------------------
# manual_draft
# ---------------------------------------------------------------------------
def test_manual_draft_with_cloze():
	d = services.manual_draft(
		"m1", "Il faut que tu [[sois:etre]] la", "You must be there", True
	)
	assert d.kind == "manual"
	assert d.id == "m1#1"
	assert d.sentence == "Il faut que tu sois la"  # spoken, marker-free
	assert d.cloze_sentence == "Il faut que tu {{c1::sois::etre}} la"
	assert d.translation == "You must be there"
	assert d.audio_stem == "Il faut que tu sois la"


def test_a_manual_cloze_names_its_audio_after_the_hidden_text():
	d = services.manual_draft(
		"m1", "Il faut que tu [[sois:etre]] la", "You must be there", True
	)
	assert services.spoken_text(d) == ("Il faut que tu sois la", "sois")


def test_a_manual_cloze_with_several_markers_names_each_hidden_part_once():
	d = services.manual_draft("m1", "[[Je:I]] [[suis]] la, [[je]] [[suis]]", "x", True)
	assert services.spoken_text(d)[1] == "Je suis je"


def test_a_manual_card_without_a_cloze_is_named_after_its_front():
	d = services.manual_draft("m1", "bonjour", "hello", True)
	assert services.spoken_text(d) == ("bonjour", "bonjour")


def test_a_manual_cloze_audio_file_starts_with_the_hidden_word(settings, anki, tts):
	d = services.manual_draft("m1", "Il faut que tu [[sois:etre]] la", "x", True)
	result = services.add_one(d, settings)
	assert re.fullmatch(r"/api/audio/sois_[0-9a-f]{10}\.mp3", result.audio_url)


def test_manual_draft_without_cloze_takes_the_front_literally():
	d = services.manual_draft("m1", "bonjour [[x]]", "hello", False)
	assert d.sentence == d.cloze_sentence == "bonjour [[x]]"


def test_manual_draft_reads_the_front_unless_told_otherwise():
	d = services.manual_draft("m1", "Je [[mange]]", "I eat", True)
	assert d.audio_side == "front"


def test_manual_draft_can_be_set_to_read_the_back():
	d = services.manual_draft("m1", "etre, subjonctif, tu", "que tu sois", True, "back")
	assert d.audio_side == "back"
	# No stem: the back has no markers, so the spoken text names its own file.
	assert d.audio_stem is None
	# The card itself is untouched -- only which side is spoken changed.
	assert d.sentence == "etre, subjonctif, tu"
	assert d.translation == "que tu sois"


# ---------------------------------------------------------------------------
# generate_batch
# ---------------------------------------------------------------------------
def sense(n=1, **kw):
	base = dict(
		sense_number=n,
		sense_description="to eat",
		sentence="Je mange",
		hidden_text="mange",
		hint="eat",
		cloze_sentence="Je {{c1::mange::eat}}",
		translation="I eat",
		level="A1",
	)
	return Sense(**{**base, **kw})


def test_generate_batch_fans_one_row_into_several_cards(monkeypatch, settings):
	monkeypatch.setattr(services, "_mistral_client", lambda: object())
	monkeypatch.setattr(
		services.mistral_connector,
		"query_senses",
		lambda c, e, lang, **kw: [sense(1), sense(2), sense(3)],
	)
	cards, errors = services.generate_batch(
		[GenerateRow(source_id="a", text="manger")], settings
	)
	assert errors == []
	# Ids are unique per card but share the source row.
	assert [c.id for c in cards] == ["a#1", "a#2", "a#3"]
	assert {c.source_id for c in cards} == {"a"}


def test_generate_batch_keeps_submission_order(monkeypatch, settings):
	monkeypatch.setattr(services, "_mistral_client", lambda: object())
	monkeypatch.setattr(
		services.mistral_connector,
		"query_senses",
		lambda c, e, lang, **kw: [sense()],
	)
	rows = [GenerateRow(source_id=f"r{i}", text=f"w{i}") for i in range(5)]
	cards, _ = services.generate_batch(rows, settings)
	assert [c.source_id for c in cards] == ["r0", "r1", "r2", "r3", "r4"]


def test_a_failing_row_becomes_an_error_and_does_not_stop_the_batch(
	monkeypatch, settings
):
	monkeypatch.setattr(services, "_mistral_client", lambda: object())

	def flaky(client, entry, lang, **kw):
		if entry.raw == "bad":
			raise RuntimeError("model exploded")
		return [sense()]

	monkeypatch.setattr(services.mistral_connector, "query_senses", flaky)
	cards, errors = services.generate_batch(
		[
			GenerateRow(source_id="a", text="good"),
			GenerateRow(source_id="b", text="bad"),
			GenerateRow(source_id="c", text="good"),
		],
		settings,
	)
	assert [c.source_id for c in cards] == ["a", "c"]
	assert len(errors) == 1
	assert errors[0].source_id == "b"
	assert "model exploded" in errors[0].message


def test_an_empty_sense_list_is_an_error_not_a_blank_card(monkeypatch, settings):
	"""A blank card would send an empty note to Anki."""
	monkeypatch.setattr(services, "_mistral_client", lambda: object())
	monkeypatch.setattr(
		services.mistral_connector, "query_senses", lambda c, e, lang, **kw: []
	)
	cards, errors = services.generate_batch(
		[GenerateRow(source_id="a", text="manger")], settings
	)
	assert cards == []
	assert len(errors) == 1


def test_as_is_rows_use_the_translate_only_path(monkeypatch, settings):
	monkeypatch.setattr(services, "_mistral_client", lambda: object())
	used = []
	monkeypatch.setattr(
		services.mistral_connector,
		"query_senses",
		lambda c, e, lang, **kw: used.append("query") or [sense()],
	)
	monkeypatch.setattr(
		services.mistral_connector,
		"translate_as_is",
		lambda c, e, lang: used.append("as_is") or [sense()],
	)
	services.generate_batch(
		[
			GenerateRow(source_id="a", text="manger", kind="generated"),
			GenerateRow(source_id="b", text="Il faut [[sois]]", kind="as_is"),
		],
		settings,
	)
	assert used == ["query", "as_is"]


def test_generate_batch_passes_sense_count_and_context_to_the_model(
	monkeypatch, settings
):
	monkeypatch.setattr(services, "_mistral_client", lambda: object())
	seen = {}

	def query(client, entry, lang, **kw):
		seen["query"] = kw
		return [sense()]

	def as_is(client, entry, lang, **kw):
		seen["as_is"] = kw
		return [sense()]

	monkeypatch.setattr(services.mistral_connector, "query_senses", query)
	monkeypatch.setattr(services.mistral_connector, "translate_as_is", as_is)
	cards, _ = services.generate_batch(
		[
			GenerateRow(
				source_id="a", text="glace", max_senses=1, context="Il se regarde."
			),
			GenerateRow(source_id="b", text="Il faut", kind="as_is", max_senses=1),
		],
		settings,
	)
	assert seen["query"] == {"max_senses": 1, "context": "Il se regarde."}
	# A translation has no senses to count and no sense to disambiguate.
	assert seen["as_is"] == {}
	assert [c.id for c in cards] == ["a#1", "b#1"]


def test_generate_batch_carries_the_gender_onto_the_card(monkeypatch, settings):
	monkeypatch.setattr(services, "_mistral_client", lambda: object())
	monkeypatch.setattr(
		services.mistral_connector,
		"query_senses",
		lambda c, e, lang, **kw: [sense(gender="feminine", part_of_speech="noun")],
	)
	cards, _ = services.generate_batch(
		[GenerateRow(source_id="a", text="glace")], settings
	)
	assert cards[0].gender == "feminine"
	assert cards[0].part_of_speech == "noun"


# ---------------------------------------------------------------------------
# preflight
# ---------------------------------------------------------------------------
def test_preflight_rejects_an_empty_batch(settings, anki):
	with pytest.raises(services.PreflightError):
		services.preflight([], settings)


def test_preflight_rejects_a_missing_key(tmp_path, anki):
	s = Settings(_env_file=None, eleven_labs_key="", audio_dir=tmp_path)
	with pytest.raises(services.PreflightError, match="ELEVEN_LABS_KEY"):
		services.preflight([draft()], s)


def test_preflight_rejects_an_unreachable_anki(settings, anki, monkeypatch):
	monkeypatch.setattr(services, "check_connection", lambda: False)
	with pytest.raises(services.PreflightError, match="not reachable"):
		services.preflight([draft()], settings)


def test_preflight_creates_only_the_decks_the_batch_needs(settings, anki):
	services.preflight(
		[draft(kind="generated"), draft(kind="as_is"), draft(kind="generated")],
		settings,
	)
	assert sorted(anki.decks) == ["French::Grammar", "French::Vocabulary"]


# ---------------------------------------------------------------------------
# add_one -- deck, note type, and failure handling
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
	"kind,deck,tag",
	[
		("generated", "French::Vocabulary", None),
		("as_is", "French::Grammar", "as-is"),
	],
)
def test_each_kind_lands_in_its_own_deck_with_its_marker_tag(
	settings, anki, tts, kind, deck, tag
):
	result = services.add_one(draft(kind=kind), settings)
	assert result.card.state == "ok"
	assert result.deck == deck
	assert anki.notes[0]["deck_name"] == deck
	assert "ankifier" in anki.notes[0]["tags"]
	if tag:
		assert tag in anki.notes[0]["tags"]


@pytest.mark.parametrize(
	"target,deck",
	[("vocabulary", "French::Vocabulary"), ("grammar", "French::Grammar")],
)
def test_a_manual_card_lands_in_its_target_deck(settings, anki, tts, target, deck):
	result = services.add_one(draft(kind="manual", deck_target=target), settings)
	assert result.deck == deck
	assert anki.notes[0]["deck_name"] == deck


def test_a_noun_is_tagged_with_its_level_and_gender(settings, anki, tts):
	services.add_one(draft(level="A2", gender="feminine"), settings)
	tags = anki.notes[0]["tags"]
	assert "A2" in tags and "feminine" in tags


def test_a_card_is_tagged_with_its_part_of_speech(settings, anki, tts):
	services.add_one(draft(part_of_speech="noun", gender="feminine"), settings)
	tags = anki.notes[0]["tags"]
	assert "noun" in tags and "feminine" in tags


def test_user_tags_are_split_cleaned_and_appended(settings, anki, tts):
	services.add_one(
		draft(level="A2", extra_tags=" food,  past tense ,,food, A2 "), settings
	)
	tags = anki.notes[0]["tags"]
	# After every derived tag, each once: the user's A2 is the level's A2.
	assert tags[-2:] == ["food", "past-tense"]
	assert tags.count("A2") == 1 and tags.count("food") == 1


def test_no_user_tags_adds_nothing(settings, anki, tts):
	services.add_one(draft(level="A2"), settings)
	assert anki.notes[0]["tags"][-1] == "A2"


def test_a_function_word_gets_no_part_of_speech_tag(settings, anki, tts):
	services.add_one(draft(part_of_speech=None), settings)
	tags = set(anki.notes[0]["tags"])
	assert not {"noun", "verb", "adjective", "adverb"} & tags
	assert not any("pos" in t or "unknown-part" in t for t in tags)


def test_a_card_with_no_gender_gets_no_gender_tag(settings, anki, tts):
	"""Not an "unknown-gender" tag: most words are not nouns."""
	services.add_one(draft(), settings)
	tags = anki.notes[0]["tags"]
	assert not {"masculine", "feminine"} & set(tags)
	assert not any("gender" in t for t in tags)


def test_a_card_with_no_level_gets_no_level_tag(settings, anki, tts):
	"""No "unknown-level" either: an untagged card already says that."""
	services.add_one(draft(level=None), settings)
	tags = anki.notes[0]["tags"]
	assert tags == settings.tags_for("generated")
	assert not any("unknown" in t for t in tags)


def test_a_cloze_sentence_becomes_a_cloze_note(settings, anki, tts):
	services.add_one(draft(cloze_sentence="Je {{c1::mange}} ici"), settings)
	assert anki.notes[0]["type"] == "Cloze"


def test_text_with_no_deletion_becomes_a_basic_note(settings, anki, tts):
	"""Anki rejects a Cloze note with zero deletions."""
	services.add_one(
		draft(sentence="Bonjour", cloze_sentence="Bonjour", translation="Hello"),
		settings,
	)
	assert anki.notes[0]["type"] == "Basic"
	assert anki.notes[0]["front"] == "Bonjour"
	assert anki.notes[0]["back"] == "Hello"


def test_audio_is_generated_from_the_spoken_sentence_not_the_cloze(settings, anki, tts):
	services.add_one(draft(), settings)
	assert tts == ["Je mange une pomme"]


def test_audio_side_back_reads_the_translation(settings, anki, tts):
	"""A conjugation prompt must not read its own answer aloud."""
	card = draft(
		kind="manual",
		word="etre, subjonctif, tu",
		sentence="etre, subjonctif, tu",
		cloze_sentence="etre, subjonctif, {{c1::tu}}",
		translation="que tu sois",
		audio_side="back",
	)
	result = services.add_one(card, settings)

	assert tts == ["que tu sois"]
	assert result.audio.state == "ok"
	# Still on the note's back field, so it only plays once the card is turned.
	assert anki.notes[0]["audio_filename"] == anki.media[0]
	# And named after what it contains, not after the front.
	assert "que_tu_sois" in anki.media[0]


def test_the_two_sides_of_one_card_get_different_audio_files(settings, anki, tts):
	front = services.add_one(draft(), settings)
	back = services.add_one(draft(id="a#2", audio_side="back"), settings)
	assert front.audio_url != back.audio_url


def test_an_empty_back_skips_the_audio_instead_of_reading_nothing(settings, anki, tts):
	result = services.add_one(draft(translation="", audio_side="back"), settings)

	assert tts == []  # never sent an empty string to ElevenLabs
	assert result.audio.state == "skipped"
	assert "the back is empty" in result.audio.detail
	# The card is still made, exactly as it is for a failed audio.
	assert result.card.state == "ok"
	assert anki.notes[0]["audio_filename"] is None
	assert result.audio_url is None


def test_a_dry_run_of_an_empty_back_says_so_rather_than_naming_a_file(
	settings, anki, tts
):
	(result,) = services.add_cards(
		[draft(translation="", audio_side="back")], settings, dry_run=True
	)
	assert "the back is empty" in result.audio.detail


def test_a_failed_audio_still_creates_the_card(settings, anki, monkeypatch):
	def boom(*a, **kw):
		raise RuntimeError("elevenlabs down")

	monkeypatch.setattr(services, "tts", boom)
	monkeypatch.setattr(services, "_elevenlabs_client", lambda: object())

	result = services.add_one(draft(), settings)
	assert result.audio.state == "error"
	assert "elevenlabs down" in result.audio.detail
	assert result.card.state == "ok"  # non-fatal
	assert result.audio_url is None
	assert anki.media == []  # nothing to store
	assert anki.notes[0]["audio_filename"] is None


def test_a_duplicate_is_a_skip_not_an_error(settings, tts, monkeypatch):
	fake = FakeAnki(
		fail_with=RuntimeError(
			"AnkiConnect error: cannot create note because it is a duplicate"
		)
	)
	for name in (
		"check_connection",
		"ensure_deck",
		"store_media_file",
		"add_cloze_note",
		"add_basic_note",
	):
		monkeypatch.setattr(services, name, getattr(fake, name))

	result = services.add_one(draft(), settings)
	assert result.card.state == "skipped"
	assert result.card.detail == "duplicate"


def test_any_other_anki_failure_is_an_error(settings, tts, monkeypatch):
	fake = FakeAnki(fail_with=RuntimeError("AnkiConnect error: deck not found"))
	for name in (
		"check_connection",
		"ensure_deck",
		"store_media_file",
		"add_cloze_note",
		"add_basic_note",
	):
		monkeypatch.setattr(services, name, getattr(fake, name))

	result = services.add_one(draft(), settings)
	assert result.card.state == "error"
	assert "deck not found" in result.card.detail


def test_audio_url_is_returned(settings, anki, tts):
	result = services.add_one(draft(), settings)
	assert result.audio_url == f"/api/audio/{anki.media[0]}"
	assert result.audio_url.startswith("/api/audio/manger_")


def test_an_accented_filename_is_percent_encoded_in_the_url(settings, anki, tts):
	"""sanitize_filename keeps accents (\\w is unicode-aware), so the URL has to
	be encoded server-side -- the client treats it as opaque."""
	result = services.add_one(
		draft(sentence="Il a brûlé le dîner", audio_stem="brûlé le dîner"), settings
	)
	assert "%" in result.audio_url
	assert " " not in result.audio_url


def test_two_cards_with_different_sentences_get_different_audio_files(
	settings, anki, tts
):
	a = services.add_one(draft(id="a#1", sentence="Je mange"), settings)
	b = services.add_one(draft(id="b#1", sentence="Je bois"), settings)
	assert a.audio_url != b.audio_url


# ---------------------------------------------------------------------------
# dry run
# ---------------------------------------------------------------------------
def test_dry_run_writes_nothing_and_spends_nothing(settings, anki, tts):
	results = services.add_cards([draft(), draft(id="b#1")], settings, dry_run=True)
	assert [r.card.state for r in results] == ["skipped", "skipped"]
	assert [r.audio.state for r in results] == ["skipped", "skipped"]
	assert anki.notes == []
	assert anki.media == []
	assert tts == []  # no credits spent


def test_dry_run_still_reports_the_deck_and_note_type(settings, anki, tts):
	(cloze_result,) = services.add_cards([draft(kind="as_is")], settings, dry_run=True)
	assert cloze_result.deck == "French::Grammar"
	assert "Cloze" in cloze_result.card.detail

	(basic_result,) = services.add_cards(
		[draft(kind="as_is", cloze_sentence="Bonjour")], settings, dry_run=True
	)
	assert "Basic" in basic_result.card.detail


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_generated_card_without_a_cloze_blocks_the_batch(
	settings, anki, tts, dry_run
):
	cards = [draft(), draft(id="b#1", word="arbre", cloze_sentence="L'arbre pousse.")]
	with pytest.raises(services.PreflightError, match="arbre"):
		services.add_cards(cards, settings, dry_run=dry_run)
	assert anki.notes == []


@pytest.mark.parametrize("kind", ["as_is", "manual"])
def test_other_kinds_may_still_be_basic_notes(settings, anki, tts, kind):
	(result,) = services.add_cards(
		[draft(kind=kind, cloze_sentence="Bonjour")], settings
	)
	assert result.card.state == "ok"


def test_dry_run_still_runs_preflight(settings, anki, monkeypatch):
	monkeypatch.setattr(services, "check_connection", lambda: False)
	with pytest.raises(services.PreflightError):
		services.add_cards([draft()], settings, dry_run=True)


def test_dry_run_does_not_create_decks(settings, anki, tts):
	"""createDeck is a write. A dry run must leave the collection untouched."""
	services.add_cards([draft(kind="manual")], settings, dry_run=True)
	assert anki.decks == []


def test_a_real_run_does_create_decks(settings, anki, tts):
	services.add_cards([draft(kind="generated")], settings)
	assert anki.decks == ["French::Vocabulary"]


def test_a_bulgarian_card_goes_to_the_bulgarian_deck(settings, anki, tts):
	card = draft(
		kind="manual",
		language="bulgarian",
		deck_target="grammar",
		sentence="Аз ям ябълка",
		cloze_sentence="Аз ям ябълка",
		translation="I eat an apple",
	)
	(result,) = services.add_cards([card], settings)
	assert anki.decks == ["Bulgarian::Vocabulary"]
	assert result.deck == anki.notes[0]["deck_name"] == "Bulgarian::Vocabulary"
	assert tts == ["Аз ям ябълка"]


def test_a_bulgarian_card_is_read_by_the_bulgarian_voice(settings, anki, monkeypatch):
	voices = []

	def fake_tts(client, text, path, *, voice_id=None, **kw):
		voices.append(voice_id)
		path.write_bytes(b"ID3fake")

	monkeypatch.setattr(services, "tts", fake_tts)
	monkeypatch.setattr(services, "_elevenlabs_client", lambda: object())
	s = settings.model_copy(update={"elevenlabs_voice_id_bulgarian": "bg-voice"})
	services.add_cards(
		[draft(), draft(id="b#1", kind="manual", language="bulgarian")], s
	)
	assert voices == [s.elevenlabs_voice_id, "bg-voice"]


@pytest.mark.parametrize("language", ["bulgarian", "arabic"])
@pytest.mark.parametrize("kind", ["generated", "as_is"])
def test_only_a_manual_card_can_be_non_french(kind, language):
	with pytest.raises(ValueError, match="only be manual"):
		draft(kind=kind, language=language)


# ---------------------------------------------------------------------------
# add_cards
# ---------------------------------------------------------------------------
def test_add_cards_returns_one_result_per_card_in_order(settings, anki, tts):
	cards = [draft(id=f"c{i}#1", sentence=f"phrase {i}") for i in range(4)]
	results = services.add_cards(cards, settings)
	assert [r.id for r in results] == ["c0#1", "c1#1", "c2#1", "c3#1"]
	assert len(anki.notes) == 4


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------
def test_duplicate_ids_uses_the_note_the_add_would_send(settings, anki):
	anki.taken = {"Je {{c1::mange::eat}} une pomme"}
	cards = [draft(), draft(id="b#1", cloze_sentence="Je {{c1::bois}} du café")]
	assert services.duplicate_ids(cards, settings) == {"a#1"}
	# Same builder as add_one: a check that disagreed with the add would let
	# the paid-for audio through anyway.
	assert anki.asked[0] == services.cloze_note(
		**services.note_args(cards[0], settings, None)
	)


def test_duplicate_ids_checks_a_basic_card_by_its_front(settings, anki):
	anki.taken = {"Bonjour"}
	card = draft(kind="as_is", sentence="Bonjour", cloze_sentence="Bonjour")
	assert services.duplicate_ids([card], settings) == {"a#1"}
	assert anki.asked[0]["modelName"] == "Basic"


def test_duplicate_ids_skips_decks_that_do_not_exist_yet(settings, anki):
	"""canAddNotes says no to a missing deck, which is not a duplicate."""
	anki.existing_decks = []
	assert services.duplicate_ids([draft()], settings) == set()
	assert anki.asked == []


def test_a_duplicate_is_skipped_before_any_audio_is_paid_for(settings, anki, tts):
	anki.taken = {"Je {{c1::mange::eat}} une pomme"}
	dup, new = services.add_cards(
		[draft(), draft(id="b#1", word="boire", cloze_sentence="Je {{c1::bois}}")],
		settings,
	)
	assert (dup.card.state, dup.card.detail) == ("skipped", "already in Anki")
	assert dup.audio.state == "skipped"
	assert new.card.state == "ok"
	assert tts == ["Je mange une pomme"] and len(anki.notes) == 1


def test_a_dry_run_reports_duplicates_too(settings, anki, tts):
	anki.taken = {"Je {{c1::mange::eat}} une pomme"}
	(result,) = services.add_cards([draft()], settings, dry_run=True)
	assert result.card.detail == "dry run -- already in Anki"


def test_a_failed_duplicate_check_does_not_fail_the_add(
	settings, anki, tts, monkeypatch
):
	def boom(notes):
		raise RuntimeError("canAddNotes unsupported")

	monkeypatch.setattr(services, "can_add_notes", boom)
	(result,) = services.add_cards([draft()], settings)
	assert result.card.state == "ok"


# ---------------------------------------------------------------------------
# Earlier notes for a word
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
	"text,query",
	[
		("la glace", r'"re:\[sound:la_glace_[0-9a-f]{10}\.mp3\]"'),
		("promener (verb)", r'"re:\[sound:promener_verb_[0-9a-f]{10}\.mp3\]"'),
		("  être ", r'"re:\[sound:être_[0-9a-f]{10}\.mp3\]"'),
	],
)
def test_word_notes_query_matches_the_audio_name_add_one_writes(text, query):
	assert services.word_notes_query(text) == query


def test_word_notes_query_matches_a_real_generated_filename(settings):
	"""The regex must match what audio_path actually names a generated card's
	file, or every earlier card is missed."""
	card = draft(word="la glace")
	name = services.audio_path(*services.spoken_text(card), settings).name
	pattern = services.word_notes_query("la glace").strip('"').removeprefix("re:")
	assert re.fullmatch(pattern, f"[sound:{name}]")


def test_existing_word_notes_counts_each_line_once(anki):
	anki.found = {services.word_notes_query("glace"): [1, 2]}
	assert services.existing_word_notes(["glace", "pain", "glace"]) == {
		"glace": 2,
		"pain": 0,
	}
	assert len(anki.queries) == 2
