"""New run (run 3, 25 Nov 2026): choosing "Custom" pre-ticked the current line-up (three golden-KYC mocks), so twice a
run started with "Mock agent · diligent" instead of "Mock agent · Judgment diligent". Custom now starts with no model
ticked, and the Models list groups the Judgment mocks under their own heading, apart from the golden-KYC mocks."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SRC = (ROOT / "apps/web/src/components/rlgym/Runs.tsx").read_text()


def test_custom_starts_empty():
    assert "if (e.target.value === 'custom') setCustom([]);" in SRC
    assert "setCustom(members)" not in SRC


def test_the_models_are_grouped_and_the_judgment_mocks_labelled():
    assert "function modelGroup(" in SRC
    assert "KYC Judgment mocks (synthetic)" in SRC
    assert "Golden KYC mocks (synthetic)" in SRC
    assert "mock-judgment-" in SRC


# --- run 3 Haiku pilot (26 Nov 2026): twice started on "Haiku 5.5 live · $0.30/episode" (v4), the dropdown's default --


def test_the_model_set_has_no_default():
    src = (ROOT / "apps/web/src/components/rlgym/Runs.tsx").read_text()
    assert "setModelSet(sets.data.items[0].id)" not in src
    assert "— choose a model set —" in src


def test_start_waits_for_a_chosen_line_up_and_names_it():
    src = (ROOT / "apps/web/src/components/rlgym/Runs.tsx").read_text()
    assert (
        "const chosen =" in src and "chosen &&" in src.split("const canStart =")[1].split("\n")[0]
    )
    assert "Runs on:" in src  # the models and versions, shown next to Start


def test_the_model_form_sets_max_observation_chars():
    """The live agent cuts each observation at params.max_observation_chars (default 12000); the Judgment policy library
    is ~39k chars, so a model version needs a larger value. The form sets it (empty: the default), keeps it on edit,
    and the model page shows it."""
    src = (ROOT / "apps/web/src/components/rlgym/Models.tsx").read_text()
    assert "Max observation characters" in src
    assert "max_observation_chars:" in src and "initial.params?.max_observation_chars" in src
    assert "observation cut at" in src
