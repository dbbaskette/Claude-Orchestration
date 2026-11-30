#!/usr/bin/env python3
"""Sync model/effort from .claude/orchestration.json into skill and agent frontmatter.

  sync_models.py                  rewrite frontmatter to match the active profile
  sync_models.py --check          print the active profile and report drift (always exits 0)
  sync_models.py --profile NAME   make NAME the active profile, then rewrite frontmatter

The tier sections at the top level of the config are the 'default' profile.
Each entry under "profiles" overrides the model or effort of some tiers.

The .claude root comes from this script's real path, so it works the same
in-project or symlinked into ~/.claude.
"""
import json
import re
import sys
from pathlib import Path

ALIASES = {"fable", "opus", "sonnet", "haiku"}
EFFORTS = {"low", "medium", "high", "xhigh", "max"}
ROUTING_COUNTS = ("max_parallel_readers", "dispatch_budget", "review_file_threshold",
                  "verification_failures_before_replan")
ROUTING_EFFORTS = ("worker_retry_effort", "executor_retry_effort")
AGENT_TIERS = ("executor", "reviewer", "worker")  # one subagent file each
TIERS = ("planner",) + AGENT_TIERS
DEFAULT = "default"
NAME = re.compile(r"[A-Za-z0-9_-]+")

ROOT = Path(__file__).resolve().parents[3]  # the .claude directory
CONFIG = ROOT / "orchestration.json"
FRONTMATTER = re.compile(r"\A---\n(.*?\n)---\n", re.S)
PROFILE_KEY = re.compile(r'^(\s*"profile"\s*:\s*)"[^"]*"', re.M)


def apply_profile(cfg, name):
    """The config with profile `name` merged over the default tiers."""
    if name == DEFAULT:
        return cfg
    merged = dict(cfg)
    for tier, override in cfg["profiles"][name].items():
        merged[tier] = {**cfg.get(tier, {}), **override}
    return merged


def validate_tiers(cfg, tiers=TIERS, where=""):
    errors = []
    for tier in tiers:
        t = cfg.get(tier)
        if not isinstance(t, dict):
            errors.append(f"{where}missing '{tier}' section")
            continue
        model, effort = str(t.get("model", "")), str(t.get("effort", ""))
        if model not in ALIASES and not re.fullmatch(r"\S*claude-\S+", model):
            errors.append(f"{where}{tier}.model '{model}' must be one of {sorted(ALIASES)} or a full claude-* model ID")
        if effort not in EFFORTS:
            errors.append(f"{where}{tier}.effort '{effort}' must be one of {sorted(EFFORTS)}")
        if tier in AGENT_TIERS and not NAME.fullmatch(str(t.get("agent", ""))):
            errors.append(f"{where}{tier}.agent must be an agent file name (letters, digits, - and _)")
    return errors


def validate(cfg):
    errors = validate_tiers(cfg)
    profiles = cfg.get("profiles", {})
    if not isinstance(profiles, dict):
        errors.append("profiles must be an object")
        profiles = {}
    for name, p in profiles.items():
        where = f"profiles.{name}: "
        if name == DEFAULT or not NAME.fullmatch(name):
            errors.append(f"profile name '{name}' must be letters, digits, - and _, and not '{DEFAULT}'")
        elif not isinstance(p, dict) or any(
                t not in TIERS or not isinstance(v, dict) or set(v) - {"model", "effort"} for t, v in p.items()):
            errors.append(f"{where}must map tiers ({', '.join(TIERS)}) to a model and/or effort")
        elif not errors:
            errors += validate_tiers(apply_profile(cfg, name), tuple(p), where)
    active = cfg.get("profile", DEFAULT)
    if active != DEFAULT and active not in profiles:
        errors.append(f"profile '{active}' is not defined; choose one of: {', '.join([DEFAULT, *profiles])}")
    routing = cfg.get("routing") if isinstance(cfg.get("routing"), dict) else {}
    for key in ROUTING_COUNTS:
        if type(routing.get(key)) is not int or routing[key] < 1:
            errors.append(f"routing.{key} must be a whole number of 1 or more")
    for key in ROUTING_EFFORTS:
        if routing.get(key) not in EFFORTS:
            errors.append(f"routing.{key} must be one of {sorted(EFFORTS)}")
    stats = cfg.get("stats", {})
    if not isinstance(stats, dict) or type(stats.get("enabled", False)) is not bool:
        errors.append("stats.enabled must be true or false")
    return errors


def set_profile(name):
    """Record `name` as the active profile, keeping the file's own layout."""
    text = CONFIG.read_text()
    line = json.dumps(name)
    if PROFILE_KEY.search(text):
        text = PROFILE_KEY.sub(lambda m: m.group(1) + line, text, count=1)
    else:
        text = text.replace("{", "{\n  \"profile\": " + line + ",", 1)
    CONFIG.write_text(text)


def targets(cfg):
    """(tier, file) pairs whose frontmatter carries that tier's model/effort."""
    yield "planner", ROOT / "skills" / "orchestrate" / "SKILL.md"
    yield "planner", ROOT / "agents" / "orchestrator.md"
    for tier in AGENT_TIERS:
        yield tier, ROOT / "agents" / f"{cfg[tier]['agent']}.md"


def get_field(fm, key):
    m = re.search(rf"^{key}:[ \t]*(.*)$", fm, re.M)
    return m.group(1).strip().strip("\"'") if m else None


def set_field(fm, key, value):
    line = f"{key}: {value}"
    if re.search(rf"^{key}:", fm, re.M):
        return re.sub(rf"^{key}:.*$", line, fm, count=1, flags=re.M)
    return fm + line + "\n"


def load():
    try:
        cfg = json.loads(CONFIG.read_text())
        return cfg, (validate(cfg) if isinstance(cfg, dict) else ["top level must be an object"])
    except (OSError, ValueError) as e:
        return None, [str(e)]


def main():
    args = sys.argv[1:]
    check = "--check" in args
    fail = 0 if check else 1  # --check never fails, so it can't abort the skill
    switch = None
    if "--profile" in args:
        i = args.index("--profile")
        switch = args[i + 1] if i + 1 < len(args) else ""
        if check or not switch or switch.startswith("-"):
            print("usage: sync_models.py --profile NAME")
            return 1

    cfg, errors = load()
    if not errors and switch:
        known = [DEFAULT, *cfg.get("profiles", {})]
        if switch not in known:
            errors = [f"profile '{switch}' is not defined; choose one of: {', '.join(known)}"]
        else:
            set_profile(switch)
            cfg, errors = load()
    if errors:
        print(f"CONFIG ERROR in {CONFIG}:", *errors, sep="\n  - ")
        return fail

    active = cfg.get("profile", DEFAULT)
    available = [DEFAULT, *cfg.get("profiles", {})]
    cfg = apply_profile(cfg, active)
    if check or switch:
        print(f"Config: {CONFIG}")
        print(f"  profile: {active} (available: {', '.join(available)})")
        for tier in TIERS:
            t = cfg[tier]
            print(f"  {tier:9} model={t['model']:8} effort={t['effort']:7} agent={t.get('agent', '(main thread)')}")
    if check:
        routing = {k: v for k, v in cfg.get("routing", {}).items() if not k.startswith("_")}
        print("  routing:", json.dumps(routing))
        print("  stats:", "on" if cfg.get("stats", {}).get("enabled") else "off")

    problems, drift = [], []
    for tier, path in targets(cfg):
        want = (cfg[tier]["model"], cfg[tier]["effort"])
        name = path.relative_to(ROOT)
        m = FRONTMATTER.match(path.read_text()) if path.exists() else None
        if not m:
            problems.append(f"{name}: file or frontmatter missing")
            continue
        fm = m.group(1)
        have = (get_field(fm, "model"), get_field(fm, "effort"))
        if have == want:
            continue
        if check:
            drift.append(f"{name}: has {have[0]}/{have[1]}, profile '{active}' says {want[0]}/{want[1]}")
        else:
            fm = set_field(set_field(fm, "model", want[0]), "effort", want[1])
            text = path.read_text()
            path.write_text(text[: m.start(1)] + fm + text[m.end(1):])
            print(f"updated {name} -> {want[0]}/{want[1]}")

    if problems:
        print("PROBLEM:", *problems, sep="\n  - ")
    if drift:
        print("DRIFT:", *drift, sep="\n  - ")
        print(f"Fix with: python3 {Path(__file__).resolve()}")
    if not problems and not drift:
        print("In sync." if check else "Done.")
    return fail if problems else 0


if __name__ == "__main__":
    sys.exit(main())
