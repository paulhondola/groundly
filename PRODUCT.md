# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Groundly is for university students studying from their own lectures, slides, notes, and past exams. They bring an MCP-capable AI host and use Groundly to find what their course actually covers, practice at the level of a topic or whole subject, and see what they have mastered. A student can also share an indexed subject with classmates.

## Product Purpose

Turn a folder of course materials into a study loop. A student indexes or imports a subject, searches for cited explanations in their AI host, browses a course map, takes practice tests, and reviews results and mastery in the local browser app. Success means being able to follow a question or explanation back to the course material and decide what to study next.

## Positioning

Groundly combines page-level citations, checks on generated study material, and a portable course index. Search returns verbatim passages with source locations. Groundly saves a topic map only when retrieval finds relevant course passages for every topic. It saves a question only when it is well formed, its citations resolve, and searching with its text returns at least one cited passage. These checks establish source relevance. The host supplies answer keys and grades written responses, and the student can inspect the evidence.

## Operating Context

- A **subject** represents one course. Students manage materials and bundles through the CLI, discuss the course with their AI host over MCP, and browse topics, take tests, and review results in the browser.
- The browser can start topic mapping, question writing, or written-answer grading through the student's signed-in Claude Code or Codex CLI on the Groundly machine. Students select the provider, model, and effort and can follow run progress.
- The study page runs locally by default. Opt-in Tailscale pairing lets a student study from a phone or tablet, with attempts saved on the Groundly computer. Device access can be revoked from that computer.

## Capabilities and Constraints

- Groundly extracts, indexes, and retrieves course material locally, including scans and mixed Romanian and English material. The AI host handles generation and may send excerpts or written answers to its provider. Groundly requires no API key or Groundly account.
- Tests can cover a subtopic, a topic, or the whole subject. The browser scores choice answers on submission, and the host grades written answers against references and cited material. Mastery requires at least ten graded answers, with nine or more correct among the latest ten.
- A `.groundly` bundle carries the searchable index, topic map, question bank, and original materials by default. An export can omit the originals and still include searchable excerpts. Personal attempts, written answers, mastery, and device sessions stay private.

## Brand Commitments

The product name is Groundly. Use the existing study vocabulary consistently, including subject, topic map, question bank, practice test, attempt, and mastery.

## Evidence on Hand

- [README](README.md) contains the public product description and an end-to-end quick start.
- [Study modes](docs/v1/use-cases/student-modes.md) records accepted workflows for topic maps, tests, grading, and browser runs. [Verification and trust](docs/v1/architecture/agents.md) defines what Groundly checks.
- Groundly is a bachelor thesis project at Universitatea Politehnica Timișoara. The [project specification](docs/v1/groundly-spec.md) documents the research context and mixed Romanian and English course corpora.

## Product Principles

- Keep course evidence within reach of the explanation, question, or feedback it supports.
- Give students a clear next step between finding a topic, practicing it, and reviewing their progress.
- Make the AI host's role and any provider data flow clear at the point of use.
- Make a course shareable while keeping the student's study history private.

## Accessibility & Inclusion

Support studying on a narrow phone screen, keyboard operation in tests and run controls, and reduced-motion preferences. Preserve Romanian diacritics in course material and search.
