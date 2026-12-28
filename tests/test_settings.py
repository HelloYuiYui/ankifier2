"""Every Settings here is built with _env_file=None so the developer's own .env
cannot change the result."""

import pytest

from ankifier.settings import Settings


def settings(**overrides) -> Settings:
	return Settings(_env_file=None, **overrides)


# ---------------------------------------------------------------------------
# Decks and tags
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
	"kind,expected",
	[
		("generated", "French::Vocabulary"),
		("as_is", "French::Grammar"),
	],
)
def test_deck_for_defaults(kind, expected):
	assert settings().deck_for(kind) == expected


def test_deck_for_honours_overrides():
	s = settings(
		anki_deck="A",
		anki_asis_deck="B",
		anki_manual_deck="C",
	)
	assert (s.deck_for("generated"), s.deck_for("as_is"), s.deck_for("manual")) == (
		"A",
		"B",
		"C",
	)


@pytest.mark.parametrize(
	"target,expected",
	[
		("vocabulary", "French::Vocabulary"),
		("grammar", "French::Grammar"),
	],
)
def test_deck_for_manual_honours_the_target(target, expected):
	assert settings().deck_for("manual", target) == expected


def test_deck_for_manual_target_follows_the_configured_decks():
	s = settings(anki_deck="A", anki_asis_deck="B", anki_manual_deck="C")
	assert (s.deck_for("manual", "vocabulary"), s.deck_for("manual", "grammar")) == (
		"A",
		"B",
	)


def test_deck_for_ignores_the_target_for_other_kinds():
	assert settings().deck_for("generated", "grammar") == "French::Vocabulary"
	assert settings().deck_for("as_is", "vocabulary") == "French::Grammar"


def test_deck_for_unknown_kind_falls_back_to_the_vocabulary_deck():
	assert settings().deck_for("something-else") == "French::Vocabulary"


@pytest.mark.parametrize("target", ["vocabulary", "grammar", None])
def test_a_bulgarian_card_has_one_deck_whatever_the_target(target):
	assert settings().deck_for("manual", target, "bulgarian") == "Bulgarian::Vocabulary"


def test_the_bulgarian_deck_is_configurable():
	s = settings(anki_bulgarian_deck="Б")
	assert s.deck_for("manual", language="bulgarian") == "Б"


def test_bulgarian_falls_back_to_the_default_voice():
	# Empty, not omitted: the setting ships with a real Bulgarian voice.
	s = settings(elevenlabs_voice_id="v", elevenlabs_voice_id_bulgarian="")
	assert (s.voice_for("french"), s.voice_for("bulgarian")) == ("v", "v")


def test_bulgarian_uses_its_own_voice_when_set():
	s = settings(elevenlabs_voice_id="v", elevenlabs_voice_id_bulgarian="bg")
	assert (s.voice_for("french"), s.voice_for("bulgarian")) == ("v", "bg")


@pytest.mark.parametrize("target", ["vocabulary", "grammar", None])
def test_an_arabic_card_has_one_deck_whatever_the_target(target):
	assert settings().deck_for("manual", target, "arabic") == "Arabic::Vocabulary"


def test_arabic_uses_the_default_voice_until_one_is_set():
	assert settings(elevenlabs_voice_id="v").voice_for("arabic") == "v"
	s = settings(elevenlabs_voice_id="v", elevenlabs_voice_id_arabic="ar")
	assert s.voice_for("arabic") == "ar"


@pytest.mark.parametrize(
	"kind,expected",
	[
		("generated", ["ankifier"]),
		("as_is", ["ankifier", "as-is"]),
		("manual", ["ankifier", "manual"]),
	],
)
def test_tags_for_defaults(kind, expected):
	assert settings().tags_for(kind) == expected


def test_tags_for_does_not_duplicate_an_already_present_marker_tag():
	s = settings(anki_tags="ankifier,as-is")
	assert s.tags_for("as_is") == ["ankifier", "as-is"]


def test_tags_for_does_not_mutate_the_base_tags():
	s = settings()
	s.tags_for("as_is")
	assert s.tags == ["ankifier"]


# ---------------------------------------------------------------------------
# Comma-separated fields
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
	"raw,expected",
	[
		("ankifier", ["ankifier"]),
		("a,b,c", ["a", "b", "c"]),
		("a, b , c", ["a", "b", "c"]),
		("a,,b", ["a", "b"]),
		("", []),
		("   ", []),
	],
)
def test_tags_splitting(raw, expected):
	assert settings(anki_tags=raw).tags == expected


def test_cors_is_empty_by_default():
	"""No CORS unless explicitly configured -- this server writes to Anki."""
	assert settings().cors_origin_list == []


def test_cors_splitting():
	s = settings(cors_origins="https://a.example, https://b.example")
	assert s.cors_origin_list == ["https://a.example", "https://b.example"]


# ---------------------------------------------------------------------------
# Paths and timeouts
# ---------------------------------------------------------------------------
def test_audio_root_is_absolute():
	"""The containment root for /api/audio/{filename} must be resolved."""
	root = settings(audio_dir="audio").audio_root
	assert root.is_absolute()
	assert root.name == "audio"


def test_anki_timeout_is_a_connect_read_pair():
	s = settings(anki_connect_timeout=1.5, anki_read_timeout=45.0)
	assert s.anki_timeout == (1.5, 45.0)


def test_credentials_default_to_empty_so_the_app_can_still_boot():
	"""/api/health must be able to report a missing key."""
	s = settings()
	assert s.ai_key == ""
	assert s.eleven_labs_key == ""
