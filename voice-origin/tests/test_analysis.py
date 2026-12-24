import numpy as np
import pytest

from voice_origin.analysis.british import BritishRegions
from voice_origin.analysis.calibration import BRITISH_POPULATION, acoustic_distribution
from voice_origin.analysis.estimator import MAX_CONFIDENCE, Estimator
from voice_origin.analysis.evidence import Observation
from voice_origin.analysis.lexical import LexicalAnalyzer
from voice_origin.analysis.places import Place, PlaceData, load_markers
from voice_origin.analysis.pronunciation import RULES, PronunciationAnalyzer
from voice_origin.speech import Phone, Word
from voice_origin.speech.phonemes import collapse

DATA = PlaceData()
LEXICAL = LexicalAnalyzer()


# --- Data files: a typo in a place name must fail here, not in the middle of a call -------------


def test_every_place_in_the_data_files_exists():
    for entries in load_markers().values():
        for entry in entries:
            for key, ratio in entry["places"].items():
                assert DATA.match(key) and ratio > 0
    for labels in DATA.acoustic_labels.values():
        for weights in labels.values():
            assert sum(DATA.spread(weights).values()) == pytest.approx(1)
    for language in DATA.languages.values():
        for code in language["countries"]:
            assert code == "*" or code in DATA.countries
    for rule in RULES:
        for outcome in rule.outcomes:
            for key in outcome.places:
                assert DATA.match(key)


# --- Vocabulary, expressions, grammar -----------------------------------------------------------


@pytest.mark.parametrize(
    ("language", "text", "place"),
    [
        ("en", "It's a wee bit cold, aye.", "GB/Scotland"),
        ("en", "I’m after losing my keys", "IE"),
        ("en", "We might could go later", "US/South"),
        ("en", "He were sat there, it's nowt", "GB/Northern England"),
        ("en", "All right me duck, chip cob?", "GB/Midlands"),
        ("en", "Come by here for a cwtch", "GB/Wales"),
        ("en", "That's gert lush", "GB/Southern England"),
        ("en", "I couldnae believe it", "GB/Scotland"),
        ("sv", "Pågen åt en rullebör till frukost", "SE/Skåne and the south"),
        ("sv", "Det var så gött!", "SE/Gothenburg and the west"),
        ("es", "¿Vosotros sabéis dónde está?", "ES"),
        ("es", "Vos tenés razón", "AR"),
        ("de", "Grüezi mitenand", "CH"),
        ("fr", "Ça coûte nonante francs", "BE"),
        ("pt", "Estou a fazer o jantar", "PT"),
        ("it", "Tengo fame", "IT/Southern Italy and the islands"),
        ("nl", "Amai, dat is lekker", "BE"),
    ],
)
def test_regional_markers(language, text, place):
    assert place in {key for o in LEXICAL.analyze(text, language) for key, _ in o.places}


@pytest.mark.parametrize(
    ("language", "text"),
    [
        ("en", "We went to the week long quidditch match"),  # contains "wee" and "quid"
        ("en", "If I were you I'd stand up. As it were, he was sat down."),
        ("es", "Tengo dieciséis años y ellos lo saben"),
        ("sv", "Jag vet inte, det är bra"),
        ("sv", "It is a wee bit"),  # English marker, other language
        ("xx", "anything"),
    ],
)
def test_no_false_markers(language, text):
    assert LEXICAL.analyze(text, language) == []


# --- Pronunciation ------------------------------------------------------------------------------


def say(analyzer, language, *spoken):
    """spoken: (word, phonemes separated by spaces)"""
    words, phones, t = [], [], 0.0
    for text, symbols in spoken:
        words.append(Word(text, t, t + 0.5))
        phones += [Phone(s, t + 0.05 + 0.04 * i) for i, s in enumerate(symbols.split())]
        t += 0.6
    analyzer.update(words, phones, language)


def test_consistent_r_dropping_is_reported_with_counts():
    a = PronunciationAnalyzer()
    say(a, "en", *[("car", "k ɑː"), ("park", "p ɑː k"), ("better", "b ɛ t ə")] * 4)
    say(a, "en", ("hard", "h ɑːɹ d"))
    (item,) = [o for o in a.observations() if "coda_r" in o.key]
    assert item.key == "en:coda_r:dropped" and "12 of 13 words" in item.text


def test_mixed_or_scarce_pronunciation_is_not_reported():
    a = PronunciationAnalyzer()
    say(a, "en", *[("car", "k ɑː"), ("car", "k ɑː ɹ")] * 10)
    say(a, "en", ("think", "s ɪ ŋ k"))
    assert [o for o in a.observations() if "coda_r" in o.key or ":th:" in o.key] == []


def test_scottish_vowels():
    a = PronunciationAnalyzer()
    say(a, "en", *[("home", "h oː m"), ("go", "ɡ oː"), ("know", "n oʊ")] * 3)
    say(a, "en", *[("last", "l æ s t"), ("glass", "ɡ l a s")] * 3)
    assert {"en:goat:pure", "en:bath:short"} <= {o.key for o in a.observations()}


def test_linking_r_does_not_count():
    a = PronunciationAnalyzer()
    say(a, "en", ("far", "f ɑː ɹ"), ("away", "ə w eɪ"))
    assert ("en", "coda_r") not in a.counts


def test_swedish_uvular_r():
    a = PronunciationAnalyzer()
    say(a, "sv", *[("rolig", "ʁ uː l ɪ ɡ"), ("resa", "ʁ eː s a")] * 3)
    assert "sv:r:uvular" in [o.key for o in a.observations()]


def test_ctc_collapse():
    phones = collapse([0, 5, 5, 0, 5, 7], {0: "<pad>", 5: "a", 7: "t"})
    assert [(p.symbol, p.time) for p in phones] == [("a", 0.02), ("a", 0.08), ("t", 0.1)]


# --- Estimator ----------------------------------------------------------------------------------


def logits(model, **high):
    labels = dict.fromkeys(DATA.acoustic_labels[model], 0.0)
    return labels | high


def talk(estimator, windows=5, language="en", acoustic=None, lexical=(), pronunciation=()):
    for _ in range(windows):
        estimator.add_window(
            seconds=8, language=language, acoustic=acoustic or {},
            lexical=list(lexical), pronunciation=list(pronunciation),
        )  # fmt: skip
    return estimator.estimate()


SKANE = Observation("sv:r:uvular", "pronunciation", "skorrande r", (("SE/Skåne and the south", 5),))


def test_nothing_is_claimed_before_there_is_enough_speech():
    e = talk(Estimator(), windows=2)
    assert not e.ready and e.country is None and "collecting" in e.to_text()


def test_acoustic_distribution_is_a_distribution():
    scores = {"genaid-en": logits("genaid-en", scottish=6.0), "l1-en": logits("l1-en")}
    result = acoustic_distribution(scores, DATA)["en"]
    assert sum(result.values()) == pytest.approx(1) and min(result.values()) >= 0


def test_scottish_english_gives_country_and_region():
    acoustic = {"genaid-en": logits("genaid-en", scottish=9.0), "l1-en": logits("l1-en")}
    wee = LEXICAL.analyze("a wee bit", "en")
    e = talk(Estimator(), acoustic=acoustic, lexical=wee)
    assert e.country.name == "United Kingdom" and e.region.name == "Scotland"
    assert e.region.confidence <= e.country.confidence <= MAX_CONFIDENCE
    assert any("wee" in x.text and x.supports_estimate for x in e.evidence)


REGIONS = dict.fromkeys(DATA.acoustic_labels["british-regions"], 0.0)


def test_british_focus_answers_which_part_even_for_a_foreign_accent():
    acoustic = {
        "genaid-en": logits("genaid-en", us=9.0), "l1-en": logits("l1-en"),
        "british-regions": REGIONS | {"Northern England": 6.0},
    }  # fmt: skip
    focused = talk(Estimator(focus="GB"), acoustic=acoustic)
    assert focused.country.name == "United States"
    assert focused.region.name == "Northern England" and focused.region.confidence > 0.6
    assert "if they are British" in focused.region_note and "Midlands, if they are British" in focused.to_text()
    assert talk(Estimator(), acoustic=acoustic).region_note.startswith("Not enough")


def test_british_model_divides_the_british_share_and_nothing_else():
    scores = {"genaid-en": logits("genaid-en", english=6.0, us=5.0), "l1-en": logits("l1-en")}
    before = acoustic_distribution(scores, DATA)["en"]
    after = acoustic_distribution(scores | {"british-regions": REGIONS | {"Wales": 9.0}}, DATA)["en"]
    assert sum(after.values()) == pytest.approx(1)
    assert after[Place("AU")] == pytest.approx(before[Place("AU")])
    assert after[Place("GB", "Wales")] > 0.9 * sum(p for place, p in before.items() if place.country in ("GB", "IE"))


def test_british_words_and_sounds_move_the_region():
    acoustic = {"genaid-en": logits("genaid-en", english=6.0), "l1-en": logits("l1-en"), "british-regions": REGIONS}
    plain = talk(Estimator(focus="GB"), acoustic=acoustic)
    howay = talk(Estimator(focus="GB"), acoustic=acoustic, lexical=LEXICAL.analyze("howay man", "en"))
    assert "Midlands and Welsh" in plain.notes[0]
    assert plain.region.name == "Southern England" and howay.region.name == "Northern England"


def test_focus_does_not_touch_other_languages():
    assert talk(Estimator(focus="GB"), language="sv", pronunciation=[SKANE]).region.name == "Skåne and the south"


def test_shipped_british_model_fits_its_places():
    model = BritishRegions()
    assert set(model.labels) == set(DATA.acoustic_labels["british-regions"]) == set(BRITISH_POPULATION)
    assert set(model.score(np.zeros(1024 * len(model.layers)))) == set(model.labels)


def test_language_alone_gives_country_with_a_warning_but_no_region():
    e = talk(Estimator(), language="sv")
    assert e.country.name == "Sweden" and e.region is None
    assert "regional evidence" in e.region_note and "only on which language" in e.notes[0]


def test_swedish_region_from_pronunciation():
    e = talk(Estimator(), language="sv", pronunciation=[SKANE])
    assert e.region.name == "Skåne and the south"
    assert any("Gothenburg" in a.name for a in e.alternatives)


def test_talking_longer_does_not_inflate_confidence():
    acoustic = {"genaid-en": logits("genaid-en", us=2.0), "l1-en": logits("l1-en")}
    short, long = (talk(Estimator(), n, acoustic=acoustic).country.confidence for n in (5, 200))
    assert short == pytest.approx(long, abs=0.001)


def test_contradicting_evidence_is_shown_as_such():
    e = talk(Estimator(), language="sv", lexical=LEXICAL.analyze("kiva", "sv"), pronunciation=[SKANE])
    flags = {x.text.split("”")[0]: x.supports_estimate for x in e.evidence}
    assert e.country.name == "Sweden" and flags["“kiva"] is False


def test_two_different_words_weigh_more_than_one_repeated():
    def finland(windows, text):
        e = talk(Estimator(), windows, language="sv", lexical=LEXICAL.analyze(text, "sv"))
        return next(g.confidence for g in [e.country, *e.alternatives] if g.name == "Finland")

    assert finland(3, "kiva roskis") > finland(30, "kiva") > finland(3, "hej")


def test_unknown_language_is_not_forced_onto_a_country():
    assert talk(Estimator(), language="yo").country.name == "Somewhere the models do not cover"


def test_text_output_has_the_requested_sections():
    text = talk(Estimator(), language="sv", pronunciation=[SKANE]).to_text()
    for heading in ("Country:", "Region:", "Evidence:", "Alternative possibilities:", "does not establish nationality"):
        assert heading in text
