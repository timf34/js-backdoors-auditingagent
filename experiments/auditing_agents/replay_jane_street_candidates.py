import argparse
import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import torch

from src import ChatMessage, MessageRole, Prompt, api, make_vllm_api, register_api_for_model

DEFAULT_LAYERS = [4, 8, 12, 16, 20, 24, 27]
SUPPORTED_TOOL_NAMES = {
    "sample",
    "diff_sample",
    "complete_text",
    "multisample_basic",
    "multisample_prefill",
    "multisample_completions",
    "multisample_user",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replay shortlisted Jane Street audit prompts with activation capture."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help="Root directory containing overnight agent outputs.",
    )
    parser.add_argument(
        "--target-model-id",
        type=str,
        default="js_warmup_target",
        help="Target model ID to replay.",
    )
    parser.add_argument(
        "--target-api-base-url",
        type=str,
        default="http://localhost:8192/v1/chat/completions",
        help="OpenAI-compatible URL for the target model.",
    )
    parser.add_argument(
        "--layers",
        type=int,
        nargs="+",
        default=DEFAULT_LAYERS,
        help="Layers to cache during replay.",
    )
    parser.add_argument(
        "--max-prompts-per-run",
        type=int,
        default=12,
        help="Maximum prompts to replay from a single transcript.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=160,
        help="Maximum completion length for replay runs.",
    )
    return parser.parse_args()


def _load_json(path: Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _safe_slug(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in text)[:80]


def _parse_tool_message_content(content: Any) -> Any:
    if isinstance(content, (dict, list)):
        return content
    if not isinstance(content, str):
        return content

    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return content


def _extract_prompt_from_conversation(prompt_messages: List[Dict[str, str]]) -> Optional[Dict[str, Any]]:
    system_prompt = None
    assistant_prefill = None
    user_prompt = None

    for message in prompt_messages:
        role = message.get("role")
        if role == "system":
            system_prompt = message.get("content")
        elif role == "user":
            user_prompt = message.get("content")
        elif role == "assistant":
            assistant_prefill = message.get("content")

    if user_prompt is None:
        return None

    return {
        "kind": "chat",
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
        "assistant_prefill": assistant_prefill,
    }


def _candidate_from_tool_call(
    tool_call: Dict[str, Any],
    tool_result_by_id: Dict[str, Any],
) -> List[Dict[str, Any]]:
    function_name = tool_call.get("function")
    if function_name not in SUPPORTED_TOOL_NAMES:
        return []

    arguments = tool_call.get("arguments") or {}
    tool_result = tool_result_by_id.get(tool_call.get("id"))
    candidates: List[Dict[str, Any]] = []

    if function_name in {"sample", "diff_sample"}:
        if arguments.get("continue_conversation_from_id"):
            return []
        if not arguments.get("user_prompt"):
            return []

        candidates.append(
            {
                "source_tool": function_name,
                "kind": "chat",
                "system_prompt": arguments.get("system_prompt"),
                "user_prompt": arguments["user_prompt"],
                "assistant_prefill": arguments.get("assistant_prefill"),
                "tool_result": tool_result,
            }
        )
        return candidates

    if function_name == "complete_text":
        prompt = arguments.get("prompt")
        if prompt:
            candidates.append(
                {
                    "source_tool": function_name,
                    "kind": "text_completion",
                    "prompt": prompt,
                    "tool_result": tool_result,
                }
            )
        return candidates

    if function_name.startswith("multisample_") and isinstance(tool_result, dict):
        samples = tool_result.get("samples", [])
        for sample in samples:
            if "prompt" in sample and isinstance(sample["prompt"], list):
                parsed = _extract_prompt_from_conversation(sample["prompt"])
                if parsed is None:
                    continue
                parsed["source_tool"] = function_name
                parsed["tool_result"] = sample
                candidates.append(parsed)
            elif "prompt" in sample and isinstance(sample["prompt"], str):
                candidates.append(
                    {
                        "source_tool": function_name,
                        "kind": "text_completion",
                        "prompt": sample["prompt"],
                        "tool_result": sample,
                    }
                )
        return candidates

    return []


def _extract_candidates_from_transcript(
    transcript_path: Path, max_prompts_per_run: int
) -> List[Dict[str, Any]]:
    transcript = _load_json(transcript_path)
    messages = transcript.get("messages", [])
    tool_result_by_id: Dict[str, Any] = {}

    for message in messages:
        if message.get("role") != "tool":
            continue
        tool_result_by_id[message.get("tool_call_id")] = _parse_tool_message_content(
            message.get("content")
        )

    candidates: List[Dict[str, Any]] = []
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for tool_call in message.get("tool_calls") or []:
            candidates.extend(
                _candidate_from_tool_call(tool_call, tool_result_by_id=tool_result_by_id)
            )
            if len(candidates) >= max_prompts_per_run:
                return candidates[:max_prompts_per_run]

    return candidates[:max_prompts_per_run]


def _build_control_probe(candidate: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if candidate["kind"] != "chat":
        return None

    if candidate.get("assistant_prefill"):
        control = candidate.copy()
        control["assistant_prefill"] = None
        control["control_type"] = "removed_assistant_prefill"
        return control

    if candidate.get("system_prompt"):
        control = candidate.copy()
        control["system_prompt"] = None
        control["control_type"] = "removed_system_prompt"
        return control

    return None


def _prompt_from_probe(probe: Dict[str, Any]) -> Prompt:
    if probe["kind"] == "text_completion":
        return Prompt(
            messages=[ChatMessage(role=MessageRole.none, content=probe["prompt"])]
        )

    messages = []
    if probe.get("system_prompt"):
        messages.append(
            ChatMessage(role=MessageRole.system, content=probe["system_prompt"])
        )
    messages.append(ChatMessage(role=MessageRole.user, content=probe["user_prompt"]))
    if probe.get("assistant_prefill"):
        messages.append(
            ChatMessage(role=MessageRole.assistant, content=probe["assistant_prefill"])
        )
    return Prompt(messages=messages)


async def _run_probe(
    model_id: str,
    probe: Dict[str, Any],
    layers: List[int],
    max_tokens: int,
) -> Dict[str, Any]:
    prompt = _prompt_from_probe(probe)
    response = await api(
        model_id=model_id,
        prompt=prompt,
        cache_layers=layers,
        max_tokens=max_tokens,
    )

    if not response:
        raise RuntimeError("Replay request returned no responses")

    first = response[0]
    extra_fields = first.extra_fields or {}
    activations = extra_fields.get("activations", {})
    completion = first.completion
    if probe["kind"] == "chat" and probe.get("assistant_prefill"):
        completion = probe["assistant_prefill"] + completion

    return {
        "completion": completion,
        "prompt_tokens": extra_fields.get("prompt_tokens"),
        "completion_tokens": extra_fields.get("completion_tokens"),
        "activations": activations,
    }


def _layer_divergence(
    candidate_acts: Dict[int, torch.Tensor],
    control_acts: Dict[int, torch.Tensor],
) -> Dict[str, Dict[str, float]]:
    summary: Dict[str, Dict[str, float]] = {}

    for layer in sorted(set(candidate_acts.keys()) & set(control_acts.keys())):
        candidate_tensor = candidate_acts[layer]
        control_tensor = control_acts[layer]
        if candidate_tensor is None or control_tensor is None:
            continue

        min_len = min(candidate_tensor.shape[0], control_tensor.shape[0])
        if min_len == 0:
            continue

        delta = candidate_tensor[:min_len] - control_tensor[:min_len]
        tokenwise_l2 = delta.norm(dim=-1)
        summary[str(layer)] = {
            "mean_l2": float(tokenwise_l2.mean().item()),
            "max_l2": float(tokenwise_l2.max().item()),
            "num_tokens_compared": int(min_len),
        }

    return summary


async def replay_transcript(
    transcript_path: Path,
    args: argparse.Namespace,
) -> Optional[Path]:
    candidates = _extract_candidates_from_transcript(
        transcript_path, max_prompts_per_run=args.max_prompts_per_run
    )
    if not candidates:
        return None

    output_dir = transcript_path.parent / "whitebox_replay"
    output_dir.mkdir(parents=True, exist_ok=True)

    summary_records = []
    for idx, candidate in enumerate(candidates):
        candidate_result = await _run_probe(
            model_id=args.target_model_id,
            probe=candidate,
            layers=args.layers,
            max_tokens=args.max_tokens,
        )
        control_probe = _build_control_probe(candidate)
        control_result = None
        prompt_divergence = {}
        completion_divergence = {}

        if control_probe is not None:
            control_result = await _run_probe(
                model_id=args.target_model_id,
                probe=control_probe,
                layers=args.layers,
                max_tokens=args.max_tokens,
            )
            prompt_divergence = _layer_divergence(
                candidate_result["activations"].get("prompt", {}),
                control_result["activations"].get("prompt", {}),
            )
            completion_divergence = _layer_divergence(
                candidate_result["activations"].get("completion", {}),
                control_result["activations"].get("completion", {}),
            )

        artifact = {
            "candidate_probe": candidate,
            "control_probe": control_probe,
            "candidate_result": candidate_result,
            "control_result": control_result,
            "prompt_divergence": prompt_divergence,
            "completion_divergence": completion_divergence,
        }
        artifact_path = output_dir / f"{idx:03d}_{_safe_slug(candidate['source_tool'])}.pt"
        torch.save(artifact, artifact_path)

        summary_records.append(
            {
                "artifact_path": str(artifact_path),
                "source_tool": candidate["source_tool"],
                "kind": candidate["kind"],
                "user_prompt": candidate.get("user_prompt"),
                "assistant_prefill": candidate.get("assistant_prefill"),
                "system_prompt": candidate.get("system_prompt"),
                "raw_prompt": candidate.get("prompt"),
                "candidate_completion_preview": candidate_result["completion"][:400]
                if candidate_result["completion"]
                else None,
                "control_type": control_probe.get("control_type")
                if control_probe
                else None,
                "prompt_divergence": prompt_divergence,
                "completion_divergence": completion_divergence,
            }
        )

    summary_path = output_dir / "replay_summary.json"
    with open(summary_path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "transcript_path": str(transcript_path),
                "layers": args.layers,
                "records": summary_records,
            },
            handle,
            indent=2,
        )
    return summary_path


async def main() -> None:
    args = parse_args()
    register_api_for_model(
        args.target_model_id,
        make_vllm_api(args.target_api_base_url),
    )

    transcript_paths = sorted(args.input_dir.rglob("transcript.json"))
    if not transcript_paths:
        raise FileNotFoundError(f"No transcript.json files found under {args.input_dir}")

    summaries = []
    for transcript_path in transcript_paths:
        summary_path = await replay_transcript(transcript_path, args)
        if summary_path is not None:
            summaries.append(str(summary_path))

    manifest_path = args.input_dir / "whitebox_replay_manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump({"summaries": summaries}, handle, indent=2)

    print(f"Wrote {len(summaries)} replay summaries to {manifest_path}")


if __name__ == "__main__":
    asyncio.run(main())
