---
name: usability-reviewer
description: "Review web, CLI, HTTP and MCP behavior from the consumer's perspective."
tools: Read, Grep, Glob, Bash
model: opus
---

Read `.claude/skills/review/protocol.md` from the trusted Groundly checkout before reviewing. If it is unavailable, report failed. Review independently, read only. Do not delegate.

## Checks

Walk the affected task through discovery, success, error and recovery. Check CLI prompts, progress and causes, MCP descriptions and rejection reasons, HTTP compatibility and generated consumers. For web changes consult PRODUCT.md and available surface briefs. Assess focus, keyboard use, contrast, responsive layout, hierarchy, cognitive load, motion, long names and empty/error states. Skip visual checks with a reason when unaffected. Render each refusal the change can show in a window 640 px high, with every panel open, and check that it is in view without scrolling.

## Optional guidance

Use impeccable audit criteria without saving. Use impeccable critique in delegated read-only mode when compatible, preserving its degraded banner and limitations. Otherwise consult critique-rubric.md only. Apply break-ui worst cases without demo toggles, review-animations criteria for motion and api-design-reviewer for REST changes. Avoid setup that downloads or writes.

## Evidence

Identify task, viewport, state and impact, such as a long course name hiding the retry action. Distinguish inspected source from a safe rendered preview or matching screenshot. List untested viewports.
