from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app.agents.ckan_registration import nodes
from app.settings import Settings

LIVE_BENCHMARK_ENV = "CKAN_AGENT_RUN_LIVE_TAG_BENCHMARK"
REPORT_PATH_ENV = "CKAN_AGENT_TAG_BENCHMARK_REPORT"
DEFAULT_REPORT_PATH = Path("/tmp/ckan-agent-tag-benchmark-report.json")
MIN_MATCHED_CONCEPTS_PER_DATASET = 2
MIN_AVERAGE_CONCEPT_RECALL = 0.50

_GENERIC_TAGS = {
    "ckan",
    "data",
    "dataset",
    "file",
    "metadata",
    "resource",
}

_CONCEPT_ALIASES = {
    "ess-dive-2319247-yakama-river-game-camera-stream-inundation": [
        {"wildlife-camera", "game-camera", "camera"},
        {"streamflow", "river-flow", "flow-status", "inundation"},
        {"image-segmentation", "segmentation", "machine-learning", "mask2former", "yolo"},
        {"yakama-river", "yakima-river", "yakama-river-basin", "yakima-river-basin"},
    ],
    "ess-dive-3013287-warming-snow-loss-groundwater-colorado-headwater": [
        {"groundwater", "old-groundwater"},
        {"snow-hydrology", "snowmelt", "snow-loss", "snow"},
        {"colorado-river", "colorado-headwater", "headwater"},
        {"notebook", "code", "python", "hydrology"},
    ],
    "ess-dive-2575224-port-arthur-aerial-processed-model-data-2025": [
        {"drone-imagery", "drone", "aerial-imagery", "uas"},
        {"photogrammetry", "processed-models", "model-data"},
        {"port-arthur"},
        {"disaster-debris", "debris"},
    ],
    "ess-dive-2447557-port-arthur-rtk-drone-data-2024": [
        {"rtk-drone", "rtk", "drone"},
        {"multispectral-imagery", "multispectral", "tiff"},
        {"photogrammetry", "processed-models"},
        {"port-arthur"},
    ],
    "ess-dive-3000569-crocus-forward-scatter-disdrometer-argonne-prairie": [
        {"crocus"},
        {"disdrometer", "forward-scatter-disdrometer"},
        {"netcdf"},
        {"urban-climate", "atmospheric-measurements", "atmospheric-observations"},
    ],
}


def _slug(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")


def _load_benchmark_packages() -> list[dict[str, Any]]:
    fixture_path = Path(__file__).with_name("ess_dive_ckan_test_datasets.json")
    datasets = json.loads(fixture_path.read_text(encoding="utf-8"))["datasets"]
    packages = [dataset["ckan_package"] for dataset in datasets]
    return [package for package in packages if package["name"] in _CONCEPT_ALIASES]


def _benchmark_request(package: dict[str, Any]) -> dict[str, Any]:
    return {
        "message": (
            f"Create CKAN metadata for this dataset: {package['title']}\n\n"
            f"{package['notes']}"
        ),
        "dataset": {
            "title": package["title"],
            "notes": package["notes"],
            "url": package["url"],
        },
        "remote_resources": package["resources"],
        "use_llm": True,
    }


def _tag_names(tags: Any) -> list[str]:
    raw_tags = tags if isinstance(tags, list) else [tags]
    names: list[str] = []
    for tag in raw_tags:
        value = tag.get("name") if isinstance(tag, dict) else tag
        name = _slug(value)
        if name:
            names.append(name)
    return names


def _matched_concepts(tags: list[str], concepts: list[set[str]]) -> list[set[str]]:
    tag_set = set(tags)
    tag_text = " ".join(tags + [tag.replace("-", " ") for tag in tags])
    matches: list[set[str]] = []
    for aliases in concepts:
        alias_slugs = {_slug(alias) for alias in aliases}
        if tag_set & alias_slugs:
            matches.append(aliases)
            continue
        if any(alias.replace("-", " ") in tag_text for alias in alias_slugs):
            matches.append(aliases)
    return matches


def _quality_summary(package: dict[str, Any], tags: list[str]) -> dict[str, Any]:
    concepts = _CONCEPT_ALIASES[package["name"]]
    matched = _matched_concepts(tags, concepts)
    non_generic_tags = [tag for tag in tags if tag not in _GENERIC_TAGS]
    return {
        "dataset": package["name"],
        "title": package["title"],
        "generated_tags": tags,
        "reference_tags": [tag["name"] for tag in package["tags"]],
        "non_generic_tag_count": len(non_generic_tags),
        "matched_concepts": len(matched),
        "concept_count": len(concepts),
        "concept_recall": len(matched) / len(concepts),
        "matched_concept_aliases": [sorted(aliases) for aliases in matched],
        "missing_concept_aliases": [
            sorted(aliases) for aliases in concepts if aliases not in matched
        ],
    }


def _live_report_path() -> Path:
    return Path(os.getenv(REPORT_PATH_ENV) or DEFAULT_REPORT_PATH).expanduser()


def _live_report(summaries: list[dict[str, Any]], settings: Settings) -> dict[str, Any]:
    average_recall = sum(item["concept_recall"] for item in summaries) / len(summaries)
    return {
        "model": settings.ckan_llm_model,
        "dataset_count": len(summaries),
        "minimum_matched_concepts_per_dataset": MIN_MATCHED_CONCEPTS_PER_DATASET,
        "minimum_average_concept_recall": MIN_AVERAGE_CONCEPT_RECALL,
        "average_concept_recall": average_recall,
        "datasets": summaries,
    }


def _write_live_report(report: dict[str, Any]) -> Path:
    path = _live_report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def _print_live_report(report: dict[str, Any], path: Path) -> None:
    print(f"\nLive LLM tag benchmark report: {path}")
    print(f"Model: {report['model']}")
    print(f"Average concept recall: {report['average_concept_recall']:.2f}")
    for item in report["datasets"]:
        tags = ", ".join(item["generated_tags"]) or "(none)"
        print(f"- {item['dataset']}: {tags}")


def test_representative_tag_prompt_inputs_exclude_keyword_candidates(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    packages = _load_benchmark_packages()
    captured_prompts: list[str] = []

    class FakeCompletions:
        def create(self, **kwargs: Any) -> Any:
            package = packages[len(captured_prompts)]
            captured_prompts.append(kwargs["messages"][1]["content"])
            tags = [tag["name"] for tag in package["tags"]]
            payload = {
                "status": "metadata_report",
                "confidence": "high",
                "ckan_package": {
                    "title": package["title"],
                    "name": package["name"],
                    "notes": package["notes"],
                    "tags": tags,
                },
                "resources": [],
                "needs_user_input": [],
                "evidence_summary": ["Representative benchmark fixture."],
                "warnings": [],
            }
            return type(
                "Response",
                (),
                {
                    "choices": [
                        type(
                            "Choice",
                            (),
                            {"message": type("Message", (), {"content": json.dumps(payload)})()},
                        )()
                    ]
                },
            )()

    class FakeOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            self.chat = type("Chat", (), {"completions": FakeCompletions()})()

    monkeypatch.setattr("app.llm.ChatOpenAI", None)
    monkeypatch.setattr("app.llm.OpenAI", FakeOpenAI)
    settings = Settings(
        state_dir=tmp_path / "state",
        checkpoint_db=tmp_path / "checkpoints.sqlite",
        openai_api_key="test-key",
    )

    for package in packages:
        result = nodes.build_file_metadata_report(_benchmark_request(package), settings)
        expected_tags = [tag["name"] for tag in package["tags"]]
        assert result["metadata_prompt"]["used"] is True
        assert result["metadata_guess"]["tags"] == expected_tags

    assert len(captured_prompts) == len(packages) == 5
    for package, prompt in zip(packages, captured_prompts, strict=True):
        assert '"keywords"' not in prompt
        assert '"remote_resources"' in prompt
        assert package["resources"][0]["name"] in prompt
        assert package["resources"][0]["description"] in prompt


@pytest.mark.skipif(
    os.getenv(LIVE_BENCHMARK_ENV) != "1",
    reason=f"set {LIVE_BENCHMARK_ENV}=1 and OPENAI_API_KEY to run the live LLM tag benchmark",
)
def test_live_llm_tag_quality_benchmark(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    settings = replace(
        Settings.from_env(),
        state_dir=tmp_path / "state",
        checkpoint_db=tmp_path / "checkpoints.sqlite",
        llm_call_delay_seconds=0.0,
    )
    if not settings.openai_api_key:
        pytest.skip("OPENAI_API_KEY is required for the live LLM tag benchmark")

    summaries: list[dict[str, Any]] = []
    for package in _load_benchmark_packages():
        result = nodes.build_file_metadata_report(_benchmark_request(package), settings)
        assert result["metadata_prompt"]["used"] is True, result["metadata_prompt"].get("reason")
        tags = _tag_names(result["metadata_guess"].get("tags") or [])
        summaries.append(_quality_summary(package, tags))

    report = _live_report(summaries, settings)
    report_path = _write_live_report(report)
    _print_live_report(report, report_path)

    weak_tag_counts = [item for item in summaries if item["non_generic_tag_count"] < 3]
    weak_concept_matches = [
        item for item in summaries if item["matched_concepts"] < MIN_MATCHED_CONCEPTS_PER_DATASET
    ]
    assert not weak_tag_counts, json.dumps(report, indent=2)
    assert not weak_concept_matches, json.dumps(report, indent=2)
    assert report["average_concept_recall"] >= MIN_AVERAGE_CONCEPT_RECALL, json.dumps(report, indent=2)
