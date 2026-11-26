from __future__ import annotations

import json

from .artifacts import ArtifactStore
from .collection import collect, recheck
from .history import load_history
from .models import Limits, Request
from .prompts import build_messages
from .safety import sha
from .errors import DocumentError
from .validation import inspect_markdown, omit_process_notes
from .writers.claude import ClaudeWriter, WriterSettings, build_request


def prepare(request: Request, limits: Limits = Limits()):
    packet = collect(request, limits)
    load_history(request, packet, limits)
    messages, view, prompt = build_messages(packet, limits)
    recheck(request, packet, limits)
    return packet, messages, view, prompt


def save_prepared(store, packet, messages, view, prompt):
    store.write("evidence-packet.json", packet.to_dict())
    store.write("source-view.json", view)
    store.write("messages.json", messages)
    store.write("prompt-metadata.json", prompt)
    for source in packet.sources:
        if source.temporal_status == "historical":
            store.write(f"records/{source.source_id}.txt", source.content)


def prepare_run(request: Request, limits: Limits = Limits()) -> dict:
    packet, messages, view, prompt = prepare(request, limits)
    store = ArtifactStore(request.output_dir)
    store.reserve()
    save_prepared(store, packet, messages, view, prompt)
    result = {"schema_version": "1.0", "mode": "prepare", "generation": {"status": "not_started", "requests": 0},
              "source_count": len(view["SOURCE"]), "snapshot": packet.snapshot,
              "target_resolution": packet.target_resolution,
              "history": packet.history, "gaps": packet.gaps, "excluded_sources": packet.excluded,
              "semantic_validation": {"status": "not_performed"}, "review": {"status": "required"},
              "output_dir": str(request.output_dir), "artifact_completion": "complete"}
    store.write("result.json", result)
    store.finish()
    return result


def finish_generation(store, request, packet, view, text, generation, limits=Limits(), *, error=None,
                      packet_hash=None):
    """One validation/storage path for direct API and host-authored Markdown."""
    validation = {"mechanical_passed": False, "issues": [], "review_required": True,
                  "semantic_validation": {"status": "not_performed"}}
    if text:
        text = omit_process_notes(text)
    if text:
        store.write("document.md", text)
        validation = inspect_markdown(text, packet, view)
    if packet_hash and sha(json.dumps(packet.to_dict(), ensure_ascii=False, sort_keys=True)) != packet_hash:
        validation["mechanical_passed"] = False
        validation["issues"].append({"code": "PACKET_CHANGED"})
    try:
        recheck(request, packet, limits)
    except DocumentError as exc:
        validation["mechanical_passed"] = False
        validation["issues"].append(exc.to_dict())
    if error:
        validation["mechanical_passed"] = False
        validation["issues"].append(error)
    store.write("validation.json", validation)
    store.write("quality-review.json", {"status": "required", "document_sha256": sha(text) if text else None,
        "reviewer": None, "scores": {k: None for k in ["normal_flow", "exceptions", "code_locations",
            "test_expectations", "historical_rationale", "citation_accuracy", "developer_comprehension"]},
        "semantic_validation": "not_performed", "developer_study_performed": False})
    result = {"schema_version": "1.0", "mode": "generate", "generation": generation,
              "validation": {"mechanical_passed": validation["mechanical_passed"], "issues": validation["issues"]},
              "review": {"status": "required"}, "semantic_validation": {"status": "not_performed"},
              "test_execution": {"status": "not_run"}, "history": packet.history,
              "target_resolution": packet.target_resolution,
              "gaps": packet.gaps, "excluded_sources": packet.excluded, "error": error,
              "output_dir": str(request.output_dir), "document_path": "document.md" if text else None,
              "artifact_completion": "complete"}
    store.write("result.json", result)
    store.finish()
    code = 1 if generation["status"] in {"failed", "not_started"} else 2 if not validation["mechanical_passed"] else 0
    return code, result


def generate_run(request: Request, settings: WriterSettings, limits: Limits = Limits(), *, writer=None) -> tuple[int, dict]:
    """Official generation path. All collection and storage preconditions precede the single API request."""
    packet, messages, view, prompt = prepare(request, limits)
    writer = writer if writer is not None else ClaudeWriter(settings, limits)
    budget = writer.preflight(messages)
    body = build_request(messages, settings)
    store = ArtifactStore(request.output_dir)
    store.reserve()
    error, text = None, None
    try:
        save_prepared(store, packet, messages, view, prompt)
        store.write("request.json", body)
        store.write("generation-settings.json", {"model": settings.model, "max_tokens": settings.max_tokens,
                                                "timeout": settings.timeout, "budget": budget})
        recheck(request, packet, limits)
        packet_hash = sha(json.dumps(packet.to_dict(), ensure_ascii=False, sort_keys=True))
        try:
            text = writer.complete(messages)
        except DocumentError as exc:
            error = exc.to_dict()
            text = writer.text
        if writer.response is not None:
            store.write("response.json", writer.response)
        return finish_generation(store, request, packet, view, text, writer.receipt, limits,
                                 error=error, packet_hash=packet_hash)
    except (DocumentError, OSError) as exc:
        # Keep a failed storage receipt if possible. Never attempt another model call.
        detail = exc.to_dict() if isinstance(exc, DocumentError) else {"code": "IO_ERROR", "message": "저장에 실패했습니다."}
        failure = {"artifact_completion": "partial", "error": detail, "generation": writer.receipt,
                   "semantic_validation": {"status": "not_performed"}}
        try:
            store.write("artifact-error.json", failure)
        except (DocumentError, OSError):
            pass
        return 1, failure
