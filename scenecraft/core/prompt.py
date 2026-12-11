"""Instruction assembly for the agent.

Order: global instruction -> concept (when the project has one) -> mode instruction -> for each enabled skill of the mode:
its SKILL.md content followed by its extra instruction. Disabled skills and
disconnected connections are never included. Extra instructions are stored
separately and never modify the skill file.
"""
from __future__ import annotations

from pathlib import Path

from scenecraft.core import concepts
from scenecraft.core.registry import MODES, Registry
from scenecraft.core.skill_files import read_skill_body


def build_instruction(reg: Registry, mode: str, concept_id: str = "") -> str:
    if mode not in MODES:
        raise ValueError(f"unknown mode: {mode}")
    parts: list[str] = []
    glob = reg.get_global_instruction().strip()
    if glob:
        parts.append("# General instructions\n" + glob)
    if concept_id:  # the concept sits between the global rules and the mode rules
        concept = concepts.prompt_section(concepts.ConceptStore(reg), concept_id)
        if concept:
            parts.append(concept)
    mode_text = reg.get_mode_instruction(mode).strip()
    if mode_text:
        parts.append(f"# Mode instruction: {MODES[mode]}\n" + mode_text)
    for skill in reg.skills_for_mode(mode):
        body = read_skill_body(Path(skill.path))
        section = f"# Skill: {skill.name}\n{body}"
        extra = skill.extra_instruction.strip()
        if extra:
            section += f"\n\n## Extra instruction ({skill.name})\n{extra}"
        parts.append(section)
    conns = reg.active_connections(mode)
    if conns:
        parts.append("# Available connections\n" + "\n".join(f"- {c.id}: {c.name} ({c.kind})" for c in conns))
    return "\n\n".join(parts) + "\n"
