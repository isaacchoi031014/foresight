"""Answer one job's question with PaperQA's agent. PaperQA itself is not changed.

usage: run_job.py JOB_FILE OUTPUT_DIR

The job file holds a question and the text of its papers. They are written to
the temporary folder and indexed afresh. PQA_MODEL names the model for every
use: agent, evidence summaries, answer and citations.
"""

import json
import os
import pathlib
import shutil
import sys
import tempfile

from paperqa import Settings, ask
from paperqa.prompts import env_system_prompt
from paperqa.settings import ParsingSettings

MAX_ANSWER_TOKENS = 8_000
MAX_AGENT_STEPS = 8  # A normal job takes four. PaperQA has no limit of its own.
# Claude 5.5 refuses a forced tool call, so the agent is asked for one instead.
# Added to PaperQA's own instruction, and the same in every version.
TOOL_REQUEST = (" In every turn, call exactly one of the available tools; "
                "do not answer with text alone.")
EVIDENCE_PIECES = 4  # Passages summarized per search for evidence (default 10).

job_file, output = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
model = os.environ["PQA_MODEL"]
job = json.loads(job_file.read_text(encoding="utf-8"))

# A fixed name: a random one could reach a prompt, and then a repeated run would
# differ. The runner gives every run a temporary folder of its own.
work = pathlib.Path(tempfile.gettempdir()) / "paper-qa-job"
shutil.rmtree(work, ignore_errors=True)
work.mkdir()
papers, index = work / "papers", work / "index"
papers.mkdir()
for paper in job["papers"]:
    (papers / f"{paper['id']}.txt").write_text(paper["text"], encoding="utf-8")


def config(**extra):
    params = {
        "model": model,
        "max_tokens": MAX_ANSWER_TOKENS,
        "timeout": 300,
        # Claude 5.5 refuses a forced tool choice and temperature.
        "additional_drop_params": ["tool_choice", "temperature"],
        **extra,
    }
    return {
        "model_list": [{"model_name": model, "litellm_params": params}],
        # A repeated request would be paid for again. PaperQA still asks again by
        # itself after some unusable replies, which is part of its own cost.
        "router_kwargs": {"num_retries": 0},
    }


parsing = {"use_doc_details": False, "multimodal": False}
if "enrichment_llm" in ParsingSettings.model_fields:  # Not used without images.
    parsing |= {"enrichment_llm": model, "enrichment_llm_config": config()}

settings = Settings(
    llm=model,
    llm_config=config(),
    summary_llm=model,
    summary_llm_config=config(),
    embedding="sparse",  # Computed locally, so it costs nothing.
    parsing=parsing,
    # One request at a time, so that the order does not depend on reply times.
    answer={"evidence_k": EVIDENCE_PIECES, "answer_max_sources": 3, "max_concurrent_requests": 1},
    agent={
        "agent_llm": model,
        "agent_llm_config": config(),
        "agent_type": "ToolSelector",
        "agent_system_prompt": env_system_prompt + TOOL_REQUEST,
        "max_timesteps": MAX_AGENT_STEPS,
        "timeout": 900,
        "index": {
            "paper_directory": str(papers),
            "index_directory": str(index),
            "use_absolute_paper_directory": False,
            "concurrency": 1,
        },
    },
)
response = ask(job["question"], settings=settings)
session = response.session
(output / "answer.json").write_text(
    json.dumps(
        {
            "status": str(response.status),
            "answer": session.answer,
            "tools": getattr(session, "tool_history", None),
            "evidence": len(session.contexts),
        },
        indent=1,
    ),
    encoding="utf-8",
)
print("status:", response.status, "| tools:", getattr(session, "tool_history", None))
# PaperQA reports a crashed agent only in its status. Let the run fail then.
sys.exit(1 if str(response.status).lower().endswith("fail") else 0)
