import { QueryClient } from "@tanstack/svelte-query";
import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";

vi.hoisted(() => {
  if (typeof globalThis.IntersectionObserver === "undefined") {
    globalThis.IntersectionObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof IntersectionObserver;
  }
});

import App from "../../../App.svelte";
import type { AttemptResult, DrawTestResponse, TopicNode, TreeResponse } from "../../api/client";
import { queryClient, queryKeys } from "../../api/queries";
import { authStore } from "../../auth.svelte";
import { navigate, route } from "../../router";
import { createThemeStore } from "../../theme.svelte";
import ResultView from "../ResultView.svelte";
import SubjectsView from "../SubjectsView.svelte";
import TestView from "../TestView.svelte";
import TreeView from "../TreeView.svelte";
import QueryHarness from "./QueryHarness.svelte";
import { loadTest, storageKey } from "../test-session";
import { dateTime } from "../../time";

function createTestQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
      },
    },
  });
}

function requestPathname(input: RequestInfo | URL): string {
  if (input instanceof Request) {
    return new URL(input.url).pathname;
  }
  if (input instanceof URL) {
    return input.pathname;
  }
  return new URL(String(input), location.origin).pathname;
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function makeTopic(id: number, title: string, questions: number): TopicNode {
  return {
    id,
    title,
    summary: "Summary for " + title,
    sources: [],
    subtopics: [],
    progress: {
      questions,
      answered: 0,
      recent: 0,
      recent_correct: 0,
      state: "not_started",
      subtopics: null,
      subtopics_mastered: null,
    },
  };
}

describe("TestView", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(async () => {
    sessionStorage.clear();
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    await navigate("/");
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(async () => {
    await navigate("/");
    container.remove();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("clears unanswered warning when the question is answered, and never re-saves after unknown_question", async () => {
    const qc = createTestQueryClient();
    const tree: TreeResponse = { title: "Parallel Systems", tree: [makeTopic(7, "Locks", 2)] };
    const drawn: DrawTestResponse = {
      questions: [
        {
          id: 101,
          topic_id: 7,
          kind: "single",
          stem: "What prevents race conditions?",
          code: null,
          options: [
            { id: 1, text: "Mutex" },
            { id: 2, text: "Sleep" },
          ],
        },
      ],
    };

    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(jsonResponse(tree));
      }
      if (pathname === "/api/subjects/PDSS/test") {
        return Promise.resolve(jsonResponse(drawn));
      }
      if (pathname === "/api/subjects/PDSS/attempts") {
        return Promise.resolve(
          jsonResponse({ error: "unknown_question", detail: "question 101 was removed" }, 400),
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TestView, props: { subject: "PDSS", topicId: 7, n: 5 } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("What prevents race conditions?");
    });
    const key = storageKey("PDSS", 7);
    expect(loadTest(key)).not.toBeNull();

    // Click Submit with 1 unanswered question -> alertdialog appears
    const submitBtn = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Submit",
    );
    submitBtn?.click();
    flushSync();
    const dialogText = container
      .querySelector('[role="alertdialog"]')
      ?.textContent?.replace(/\s+/g, " ");
    expect(dialogText).toContain("1 question is unanswered");

    // Answer the question -> confirmation banner disappears immediately
    const radio = container.querySelector<HTMLInputElement>('input[type="radio"]');
    radio?.click();
    flushSync();
    expect(container.querySelector('[role="alertdialog"]')).toBeNull();

    // Submit again -> server responds unknown_question -> storage dropped and never re-saved
    submitBtn?.click();
    await vi.waitFor(() => {
      expect(container.textContent).toContain("question 101 was removed");
    });
    expect(loadTest(key)).toBeNull();

    // Interacting with another option after unknown_question must never re-save to sessionStorage
    const radios = container.querySelectorAll<HTMLInputElement>('input[type="radio"]');
    radios[1]?.click();
    flushSync();
    expect(loadTest(key)).toBeNull();

    void unmount(instance);
  });

  it("refreshes tree title on subject invalidation without redrawing GET /api/subjects/{subject}/test (Review Focus #4)", async () => {
    const qc = createTestQueryClient();
    let treeCalls = 0;
    let testCalls = 0;
    const drawn: DrawTestResponse = {
      questions: [
        {
          id: 101,
          topic_id: 7,
          kind: "single",
          stem: "What prevents race conditions?",
          code: null,
          options: [
            { id: 1, text: "Mutex" },
            { id: 2, text: "Sleep" },
          ],
        },
      ],
    };

    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/subjects/PDSS/tree") {
        treeCalls += 1;
        return Promise.resolve(
          jsonResponse({
            title: treeCalls === 1 ? "Parallel Systems" : "Parallel & Distributed Systems",
            tree: [makeTopic(7, treeCalls === 1 ? "Locks" : "Locks & Mutexes", 2)],
          }),
        );
      }
      if (pathname === "/api/subjects/PDSS/test") {
        testCalls += 1;
        return Promise.resolve(jsonResponse(drawn));
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TestView, props: { subject: "PDSS", topicId: 7, n: 5 } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("What prevents race conditions?");
    });
    expect(container.textContent).toContain("Parallel Systems");
    expect(container.textContent).toContain("Locks");
    expect(treeCalls).toBe(1);
    expect(testCalls).toBe(1);

    const radio = container.querySelector<HTMLInputElement>('input[type="radio"]');
    radio?.click();
    flushSync();
    expect(radio?.checked).toBe(true);
    const key = storageKey("PDSS", 7);
    const initialToken = loadTest(key)?.token;
    expect(initialToken).toBeTruthy();

    await qc.invalidateQueries({ queryKey: queryKeys.subject("PDSS") });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Parallel & Distributed Systems");
    });
    expect(container.textContent).toContain("Locks & Mutexes");
    expect(treeCalls).toBe(2);
    expect(testCalls).toBe(1);
    expect(radio?.checked).toBe(true);
    expect(loadTest(key)?.token).toBe(initialToken);

    void unmount(instance);
  });

  it("submits answers, drops draft, invalidates subject queries, and navigates to attempt result", async () => {
    const qc = createTestQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    let submittedBody: unknown = null;
    const tree: TreeResponse = { title: "Intro CS", tree: [makeTopic(7, "Basics", 2)] };
    const drawn: DrawTestResponse = {
      questions: [
        {
          id: 101,
          topic_id: 7,
          kind: "single",
          stem: "What prevents race conditions?",
          code: null,
          options: [
            { id: 1, text: "Mutex" },
            { id: 2, text: "Sleep" },
          ],
        },
      ],
    };

    globalThis.fetch = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/subjects/CS%20101/tree") {
        return jsonResponse(tree);
      }
      if (pathname === "/api/subjects/CS%20101/test") {
        return jsonResponse(drawn);
      }
      if (pathname === "/api/subjects/CS%20101/attempts" && input instanceof Request) {
        submittedBody = await input.json();
        return jsonResponse({ id: 42 }, 201);
      }
      return jsonResponse({});
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TestView, props: { subject: "CS 101", topicId: 7, n: 5 } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("What prevents race conditions?");
    });

    const key = storageKey("CS 101", 7);
    const storedToken = loadTest(key)?.token;
    expect(storedToken).toBeTruthy();

    const mutexLabel = Array.from(container.querySelectorAll("label")).find((l) =>
      l.textContent?.includes("Mutex"),
    );
    mutexLabel?.querySelector<HTMLInputElement>('input[type="radio"]')?.click();
    flushSync();

    const submitBtn = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Submit",
    );
    submitBtn?.click();

    await vi.waitFor(() => {
      expect(window.location.pathname).toBe("/s/CS%20101/attempts/42");
    });

    expect(submittedBody).toEqual({
      token: storedToken,
      topic_id: 7,
      answers: [{ question_id: 101, selected: [1] }],
    });
    expect(loadTest(key)).toBeNull();
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: queryKeys.subject("CS 101") });
    expect(route.params.subject).toBe("CS 101");
    expect(route.params.id).toBe("42");

    void unmount(instance);
  });

  it("shows test draw error immediately while tree query is still pending", async () => {
    const qc = createTestQueryClient();
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/subjects/PDSS/test") {
        return Promise.resolve(
          jsonResponse({ error: "unknown_topic", detail: "Unknown topic 999" }, 400),
        );
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return new Promise<Response>(() => {});
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TestView, props: { subject: "PDSS", topicId: 999, n: 5 } },
    });

    await vi.waitFor(() => {
      expect(container.querySelector('[role="alert"]')?.textContent).toContain("Unknown topic 999");
    });
    expect(container.textContent).not.toContain("Drawing test…");

    void unmount(instance);
  });

  it("keeps the new test's Submit button enabled when switching topics mid-submit", async () => {
    const qc = createTestQueryClient();
    let resolveSlowSubmit!: (res: Response) => void;
    const tree: TreeResponse = {
      title: "Parallel Systems",
      tree: [makeTopic(7, "Locks", 2), makeTopic(8, "Channels", 2)],
    };
    const makeDrawn = (qId: number, stem: string): DrawTestResponse => ({
      questions: [
        {
          id: qId,
          topic_id: qId === 101 ? 7 : 8,
          kind: "single",
          stem,
          code: null,
          options: [
            { id: 1, text: "Option A" },
            { id: 2, text: "Option B" },
          ],
        },
      ],
    });

    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url =
        input instanceof Request ? new URL(input.url) : new URL(String(input), location.origin);
      if (url.pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(jsonResponse(tree));
      }
      if (url.pathname === "/api/subjects/PDSS/test") {
        const topic = url.searchParams.get("topic");
        return Promise.resolve(
          jsonResponse(
            topic === "7"
              ? makeDrawn(101, "Locks question?")
              : makeDrawn(102, "Channels question?"),
          ),
        );
      }
      if (url.pathname === "/api/subjects/PDSS/attempts") {
        return new Promise<Response>((resolve) => {
          resolveSlowSubmit = resolve;
        });
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TestView, props: { subject: "PDSS", topicId: 7, n: 5 } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Locks question?");
    });

    container.querySelector<HTMLInputElement>('input[type="radio"]')?.click();
    flushSync();
    Array.from(container.querySelectorAll("button"))
      .find((b) => b.textContent?.trim() === "Submit")
      ?.click();
    flushSync();

    await vi.waitFor(() => {
      expect(resolveSlowSubmit).toBeTypeOf("function");
    });

    // Switch to topic 8 while topic 7's submission is still in flight
    instance.setProps({ subject: "PDSS", topicId: 8, n: 5 });
    await vi.waitFor(() => {
      expect(container.textContent).toContain("Channels question?");
    });

    const submitBtn = Array.from(container.querySelectorAll("button")).find(
      (b) => b.textContent?.trim() === "Submit",
    );
    expect(submitBtn).toBeDefined();
    expect(submitBtn?.disabled).toBe(false);

    // Resolving the stale submit from topic 7 must not navigate away from topic 8
    resolveSlowSubmit(jsonResponse({ id: 55 }, 201));
    await new Promise((r) => setTimeout(r, 0));
    expect(container.textContent).toContain("Channels question?");

    void unmount(instance);
  });
});

describe("SubjectsView", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("confirms the first map launch and sends a subsequent action with the saved settings", async () => {
    queryClient.removeQueries({ queryKey: queryKeys.subjects() });
    // The effort slider measures its track; jsdom has no ResizeObserver.
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    const posted: unknown[] = [];
    let savedMap = false;
    globalThis.fetch = vi.fn().mockImplementation(async (request: Request) => {
      const path = requestPathname(request);
      if (path === "/api/runs") {
        return jsonResponse({
          available: true,
          providers: [
            {
              id: "claude",
              label: "Claude Code",
              available: true,
              reason: null,
              supports_default_model: true,
              models: [{ id: "sonnet", label: "Sonnet", efforts: ["high"] }],
              default_model: "sonnet",
            },
            {
              id: "codex",
              label: "Codex",
              available: true,
              reason: null,
              supports_default_model: true,
              models: [],
              default_model: null,
            },
          ],
          reason: null,
          run: null,
          target: 10,
        });
      }
      if (path.endsWith("/runs") && request.method === "POST") {
        const body = await request.json();
        posted.push(body);
        savedMap = true;
        return jsonResponse(
          {
            id: posted.length,
            kind: "map",
            subject: path.split("/")[3],
            selection: body.selection,
            status: "done",
            summary: "Topic map created.",
            map_written: true,
            steps: [],
          },
          202,
        );
      }
      if (path === "/api/subjects") {
        return jsonResponse([
          { subject: "one", title: "First course", has_tree: savedMap, can_map: !savedMap },
          { subject: "two", title: "Second course", has_tree: false, can_map: true },
          { subject: "empty", title: "Empty course", has_tree: false },
        ]);
      }
      return jsonResponse({ hosts: [], indexing: [], recent: [] });
    }) as typeof fetch;
    const instance = mount(QueryHarness, {
      target: container,
      props: { client: queryClient, component: SubjectsView, props: {} },
    });
    function click(text: string, root: ParentNode = document) {
      const button = Array.from(root.querySelectorAll("button")).find((candidate) =>
        candidate.textContent?.trim().startsWith(text),
      );
      expect(button).toBeTruthy();
      button?.click();
      flushSync();
    }
    await vi.waitFor(() => {
      expect(container.textContent?.match(/Create topic map/g)).toHaveLength(2);
    });
    click("Create topic map", container);
    expect(posted).toHaveLength(0);
    await vi.waitFor(() =>
      expect(document.querySelector('[aria-label="Agent configuration"]')).toBeTruthy(),
    );
    expect(document.querySelector('[aria-label="Providers"]')?.textContent).toContain("Codex");
    click("Sonnet");
    const effort = document.querySelector<HTMLElement>('[role="slider"][aria-label="Effort"]');
    expect(effort?.getAttribute("aria-valuetext")).toBe("Default");
    effort?.dispatchEvent(new KeyboardEvent("keydown", { key: "End", bubbles: true }));
    flushSync();
    expect(effort?.getAttribute("aria-valuetext")).toBe("High");
    click("Run");
    await vi.waitFor(() => {
      expect(posted).toHaveLength(1);
      expect(container.textContent?.match(/Create topic map/g)).toHaveLength(1);
    });
    const expected = {
      kind: "map",
      selection: { provider: "claude", model: "sonnet", effort: "high" },
    };
    expect(posted[0]).toEqual(expected);
    click("Create topic map", container);
    await vi.waitFor(() => expect(posted[1]).toEqual(expected));
    void unmount(instance);
    queryClient.removeQueries({ queryKey: queryKeys.subjects() });
  });

  it("removes a waiting map from its subject card", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    const qc = createTestQueryClient();
    const subjects = ["active", "first", "second"].map((subject) => ({
      subject,
      title: subject + " course",
      has_tree: false,
      can_map: true,
    }));
    const map = (id: number, subject: string, status: "running" | "queued") => ({
      id,
      subject,
      status,
      kind: "map",
      topic_id: null,
      started_at: "2026-12-04T09:00:00Z",
      selection: { provider: "claude" },
      steps: [],
    });
    const first = map(42, "first", "queued");
    const second = map(43, "second", "queued");
    const removed: unknown[] = [];
    globalThis.fetch = vi.fn(async (request: Request) => {
      switch (requestPathname(request)) {
        case "/api/subjects":
          return jsonResponse(subjects);
        case "/api/runs":
          return jsonResponse({
            available: true,
            run: map(41, "active", "running"),
            queue: [first, second],
          });
        case "/api/runs/queue/remove":
          removed.push({ method: request.method, body: await request.json() });
          return jsonResponse({ queue: [second] });
        default:
          return jsonResponse({ hosts: [], indexing: [], recent: [] });
      }
    }) as typeof fetch;
    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: SubjectsView, props: {} },
    });
    function cardButton(subject: string, text: string) {
      const card = container.querySelector(`a[href="/s/${subject}"]`)?.closest("li");
      return [...(card?.querySelectorAll("button") ?? [])].find(
        (button) => button.textContent?.trim() === text || button.title === text,
      );
    }
    try {
      await vi.waitFor(() => expect(cardButton("first", "Waiting · 1st")?.disabled).toBe(true));
      expect(cardButton("active", "Remove from queue")).toBeUndefined();
      const remove = cardButton("first", "Remove from queue");
      expect(remove?.getAttribute("aria-label")).toBe("Remove from queue for first course");
      remove?.click();

      await vi.waitFor(() => {
        expect(cardButton("first", "Create topic map")?.disabled).toBe(false);
        expect(cardButton("first", "Remove from queue")).toBeUndefined();
        expect(cardButton("second", "Waiting · 1st")?.disabled).toBe(true);
      });
      expect(removed).toEqual([{ method: "POST", body: { id: 42 } }]);
    } finally {
      await unmount(instance);
    }
  });

  it("renders subjects from GET /api/subjects and caches them in QueryClient", async () => {
    const qc = createTestQueryClient();
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects") {
        return Promise.resolve(
          jsonResponse([
            {
              subject: "PDSS",
              title: "Parallel Systems",
              has_tree: true,
              error: null,
              topics: 3,
              leaves: 5,
              leaves_mastered: 2,
              last_test_at: new Date(Date.now() - 2 * 86_400_000).toISOString(),
            },
            { subject: "OS", title: "", has_tree: false, error: null },
          ]),
        );
      }
      if (pathname === "/api/activity") {
        return Promise.resolve(jsonResponse({ hosts: [], indexing: [], recent: [] }));
      }
      return Promise.resolve(jsonResponse([]));
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: SubjectsView },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Parallel Systems");
    });

    expect(document.title).toBe("Groundly");
    expect(container.textContent).toContain("PDSS");
    const text = container.textContent?.replace(/\s+/g, " ") ?? "";
    expect(text).toContain("Ready to study");
    expect(text).toContain("3 topics");
    expect(text).toContain("2/5 mastered");
    expect(text).toContain("Last test 2 d ago");
    expect(container.querySelector('svg[aria-label="2 of 5 mastered"]')).not.toBeNull();
    expect(text).toContain("Indexed, no map yet");
    expect(text).toContain("Map my OS course.");
    expect(container.querySelector('a[href="/s/PDSS"]')).not.toBeNull();
    expect(qc.getQueryData(queryKeys.subjects())).toHaveLength(2);

    void unmount(instance);
  });

  it("displays an alert when GET /api/subjects fails", async () => {
    const qc = createTestQueryClient();
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects") {
        return Promise.resolve(
          jsonResponse({ error: "db_error", detail: "Database unavailable" }, 500),
        );
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: SubjectsView },
    });

    await vi.waitFor(() => {
      const alert = container.querySelector('[role="alert"]');
      expect(alert?.textContent).toContain("Database unavailable");
    });

    void unmount(instance);
  });
});

describe("TreeView", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("resets stale title and actions on unmount and ignores late responses after unmount", async () => {
    const qc = createTestQueryClient();
    let resolveSlowTree!: (res: Response) => void;
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return new Promise<Response>((resolve) => {
          resolveSlowTree = resolve;
        });
      }
      return Promise.resolve(jsonResponse([]));
    });
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TreeView, props: { subject: "PDSS" } },
    });
    flushSync();

    await vi.waitFor(() => {
      expect(resolveSlowTree).toBeTypeOf("function");
    });

    // Navigate away before /tree resolves
    void unmount(instance);
    document.title = "Groundly";

    resolveSlowTree(jsonResponse({ title: "Parallel Systems", tree: [makeTopic(1, "Intro", 5)] }));
    await new Promise((r) => setTimeout(r, 0));

    expect(document.title).toBe("Groundly");
  });

  it("updates the open topic drawer question count in place on SSE invalidation without closing the drawer", async () => {
    const qc = createTestQueryClient();
    let treeCalls = 0;
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        treeCalls += 1;
        const questions = treeCalls === 1 ? 2 : 10;
        return Promise.resolve(
          jsonResponse({ title: "Parallel Systems", tree: [makeTopic(7, "Locks", questions)] }),
        );
      }
      if (pathname === "/api/subjects/PDSS/attempts") {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TreeView, props: { subject: "PDSS" } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Locks");
    });

    const topicBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Locks"),
    );
    topicBtn?.click();
    flushSync();

    const drawer = container.querySelector('aside[aria-label="Topic details"]');
    expect(drawer?.classList.contains("open")).toBe(true);
    expect(drawer?.textContent?.replace(/\s+/g, " ")).toContain("2 questions");

    await qc.invalidateQueries({ queryKey: queryKeys.subject("PDSS") });

    await vi.waitFor(() => {
      expect(drawer?.textContent?.replace(/\s+/g, " ")).toContain("10 questions");
    });
    expect(drawer?.classList.contains("open")).toBe(true);
    expect(drawer?.textContent).toContain("Locks");

    void unmount(instance);
  });

  it("shows Copy prompt and per-provider setup reasons when no page-run agent is available", async () => {
    const qc = createTestQueryClient();
    const adapterHint = "CLI detected (claude) — needs the claude-agent-acp ACP adapter.";
    const installCmd = "npm install -g @agentclientprotocol/claude-agent-acp";
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({
            available: false,
            providers: [
              {
                id: "claude",
                label: "Claude Code",
                available: false,
                reason: "no_host",
                detail: adapterHint,
                install_command: installCmd,
                supports_default_model: true,
                models: null,
                default_model: null,
              },
              {
                id: "agy",
                label: "Antigravity",
                available: false,
                reason: "incompatible_host",
                detail: "CLI detected (agy) — not yet qualified for darwin/arm64 page runs.",
                install_command: null,
                supports_default_model: true,
                models: null,
                default_model: null,
              },
            ],
            reason: "incompatible_host",
            target: 10,
            run: null,
            queue: [],
            recent: [],
          }),
        );
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(
          jsonResponse({ title: "Parallel Systems", tree: [makeTopic(7, "Semaphores", 0)] }),
        );
      }
      if (pathname === "/api/subjects/PDSS/attempts") {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TreeView, props: { subject: "PDSS" } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Semaphores");
    });

    const topicBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Semaphores"),
    );
    topicBtn?.click();
    flushSync();

    const drawer = container.querySelector('aside[aria-label="Topic details"]');
    await vi.waitFor(() => {
      expect(drawer?.textContent).toContain("Copy prompt");
      expect(drawer?.textContent).toContain("Local agent runs unavailable — why?");
    });
    expect(drawer?.textContent).toContain(adapterHint);
    expect(drawer?.textContent).toContain(installCmd);
    expect(drawer?.textContent).toContain(
      "CLI detected (agy) — not yet qualified for darwin/arm64 page runs.",
    );

    void unmount(instance);
  });

  it("clears open drawer and filter and does not flash PDSS topics when switching to pending PASSC", async () => {
    const qc = createTestQueryClient();
    let resolvePasscTree!: (res: Response) => void;
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(
          jsonResponse({ title: "Parallel Systems", tree: [makeTopic(7, "Locks", 2)] }),
        );
      }
      if (pathname === "/api/subjects/PASSC/tree") {
        return new Promise<Response>((resolve) => {
          resolvePasscTree = resolve;
        });
      }
      if (
        pathname === "/api/subjects/PDSS/attempts" ||
        pathname === "/api/subjects/PASSC/attempts"
      ) {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: TreeView, props: { subject: "PDSS" } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Locks");
    });

    // Open Locks drawer and set search filter
    const topicBtn = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Locks"),
    );
    topicBtn?.click();
    flushSync();

    const searchInput = container.querySelector<HTMLInputElement>(
      'input[aria-label="Filter topics"]',
    );
    expect(searchInput).not.toBeNull();
    if (searchInput) {
      searchInput.value = "Lock";
      searchInput.dispatchEvent(new Event("input", { bubbles: true }));
    }
    flushSync();
    expect(container.querySelector("aside.open")?.textContent?.replace(/\s+/g, " ")).toContain(
      "2 questions",
    );

    // Switch subject from cached PDSS to pending PASSC
    instance.setProps({ subject: "PASSC" });
    flushSync();

    // Must immediately show loading and NOT flash PDSS topic titles or open drawer
    expect(container.textContent).toContain("Loading topic map…");
    expect(container.textContent).not.toContain("Locks");
    expect(container.querySelector("aside.open")).toBeNull();
    expect(container.textContent?.replace(/\s+/g, " ")).not.toContain("2 questions");

    // Resolve PASSC and ensure filter was reset (Capabilities is visible) and drawer remains closed
    await vi.waitFor(() => {
      expect(resolvePasscTree).toBeTypeOf("function");
    });
    resolvePasscTree(
      jsonResponse({ title: "Applied Security", tree: [makeTopic(9, "Capabilities", 4)] }),
    );
    await vi.waitFor(() => {
      expect(container.textContent).toContain("Capabilities");
    });
    expect(container.querySelector("aside.open")).toBeNull();

    void unmount(instance);
  });
});

describe("ResultView", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(() => {
    container.remove();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("renders fallback phrase when host is unavailable and resolves topic scope via tree", async () => {
    const qc = createTestQueryClient();
    const attempt: AttemptResult = {
      id: 4,
      submitted_at: "2026-11-24 12:00",
      scope_topic_id: 7,
      score: { correct: 0, graded: 0, awaiting: 1 },
      provisional: true,
      answers: [
        {
          answer_id: 10,
          question_id: 101,
          kind: "open",
          state: "awaiting",
          removed: false,
          stem: "Explain deadlock.",
          code: null,
          options: [],
          text: "Four Coffman conditions.",
          reference_answer: "Mutual exclusion, hold and wait, no preemption, circular wait.",
          comment: null,
          sources: [],
        },
      ],
      topics: [],
    };
    const tree: TreeResponse = { title: "Parallel Systems", tree: [makeTopic(7, "Deadlocks", 5)] };

    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/attempts/4") {
        return Promise.resolve(jsonResponse(attempt));
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(jsonResponse(tree));
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: ResultView, props: { subject: "PDSS", attemptId: 4 } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Deadlocks · " + dateTime("2026-11-24 12:00"));
    });
    expect(container.textContent).toContain("grade my test");
    expect(container.textContent).not.toContain("Grade now");

    void unmount(instance);
  });

  it("refreshes awaiting open-answer verdicts in place when subject queries are invalidated", async () => {
    const qc = createTestQueryClient();
    let attemptCalls = 0;
    const makeAttempt = (graded: boolean): AttemptResult => ({
      id: 4,
      submitted_at: "2026-11-24 12:00",
      scope_topic_id: 7,
      score: graded
        ? { correct: 1, graded: 1, awaiting: 0 }
        : { correct: 0, graded: 0, awaiting: 1 },
      provisional: !graded,
      answers: [
        {
          answer_id: 10,
          question_id: 101,
          kind: "open",
          state: graded ? "correct" : "awaiting",
          removed: false,
          stem: "Explain deadlock.",
          code: null,
          options: [],
          text: "Four Coffman conditions.",
          reference_answer: "Mutual exclusion, hold and wait, no preemption, circular wait.",
          comment: graded ? "Covers all four Coffman conditions." : null,
          sources: [],
        },
      ],
      topics: [],
    });
    const tree: TreeResponse = { title: "Parallel Systems", tree: [makeTopic(7, "Deadlocks", 5)] };

    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/attempts/4") {
        attemptCalls += 1;
        return Promise.resolve(jsonResponse(makeAttempt(attemptCalls > 1)));
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(jsonResponse(tree));
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: ResultView, props: { subject: "PDSS", attemptId: 4 } },
    });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("Awaiting review");
    });
    expect(container.textContent).toContain("0 / 0 correct");
    expect(container.textContent).toContain("provisional, 1 awaiting review");
    expect(attemptCalls).toBe(1);

    await qc.invalidateQueries({ queryKey: queryKeys.subject("PDSS") });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("1 / 1 correct");
    });
    expect(attemptCalls).toBe(2);
    expect(container.textContent).toContain("Correct");
    expect(container.textContent).toContain("Covers all four Coffman conditions.");
    expect(container.textContent).not.toContain("Awaiting review");

    void unmount(instance);
  });

  it("renders attempt 404 error immediately while tree query is still pending", async () => {
    const qc = createTestQueryClient();
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/attempts/999") {
        return Promise.resolve(
          jsonResponse({ error: "unknown_attempt", detail: "Unknown attempt 999" }, 404),
        );
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return new Promise<Response>(() => {});
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: ResultView, props: { subject: "PDSS", attemptId: 999 } },
    });

    await vi.waitFor(() => {
      expect(container.querySelector('[role="alert"]')?.textContent).toContain(
        "Unknown attempt 999",
      );
    });
    expect(container.textContent).not.toContain("Loading results…");

    void unmount(instance);
  });

  it("does not flash Whole course header before tree resolves on a topic-scoped attempt", async () => {
    const qc = createTestQueryClient();
    let resolveTree!: (res: Response) => void;
    const attempt: AttemptResult = {
      id: 4,
      submitted_at: "2026-11-24 12:00",
      scope_topic_id: 7,
      score: { correct: 1, graded: 1, awaiting: 0 },
      provisional: false,
      answers: [],
      topics: [],
    };
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects/PDSS/attempts/4") {
        return Promise.resolve(jsonResponse(attempt));
      }
      if (pathname === "/api/subjects/PDSS/tree") {
        return new Promise<Response>((resolve) => {
          resolveTree = resolve;
        });
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: ResultView, props: { subject: "PDSS", attemptId: 4 } },
    });

    await vi.waitFor(() => {
      expect(resolveTree).toBeTypeOf("function");
    });
    expect(container.textContent).toContain("Loading results…");
    expect(container.textContent).not.toContain("Whole course");

    resolveTree(jsonResponse({ title: "Parallel Systems", tree: [makeTopic(7, "Deadlocks", 5)] }));
    await vi.waitFor(() => {
      expect(container.textContent).toContain("Deadlocks · " + dateTime("2026-11-24 12:00"));
    });

    void unmount(instance);
  });
});

describe("App shell", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;

  beforeEach(async () => {
    sessionStorage.clear();
    queryClient.clear();
    authStore.resetForTests();
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    await navigate("/");
    container = document.createElement("div");
    document.body.appendChild(container);
  });

  afterEach(async () => {
    await navigate("/");
    queryClient.clear();
    authStore.resetForTests();
    container.remove();
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  it("renders QueryClientProvider + sv-router views and derives breadcrumb without double-decoding %", async () => {
    globalThis.fetch = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const pathname = requestPathname(input);
      if (pathname === "/api/auth") {
        return Promise.resolve(
          jsonResponse({
            access: "loopback",
            paired: true,
            tailscale_enabled: false,
            paired_devices: 0,
          }),
        );
      }
      if (pathname === "/api/runs") {
        return Promise.resolve(
          jsonResponse({ available: false, reason: "no_host", target: 10, run: null }),
        );
      }
      if (pathname === "/api/subjects") {
        return Promise.resolve(
          jsonResponse([{ subject: "100%", title: "100% Course", has_tree: true, error: null }]),
        );
      }
      if (pathname === "/api/subjects/100%25/tree" || pathname === "/api/subjects/PDSS/tree") {
        return Promise.resolve(jsonResponse({ title: "Course Title", tree: [] }));
      }
      if (
        pathname === "/api/subjects/100%25/attempts" ||
        pathname === "/api/subjects/PDSS/attempts"
      ) {
        return Promise.resolve(jsonResponse([]));
      }
      if (pathname === "/api/subjects/100%25/test") {
        return Promise.resolve(jsonResponse({ questions: [] }));
      }
      if (pathname === "/api/subjects/PDSS/attempts/42") {
        return Promise.resolve(
          jsonResponse({
            id: 42,
            submitted_at: "2026-11-24 12:00",
            scope_topic_id: null,
            score: { correct: 1, graded: 1, awaiting: 0 },
            provisional: false,
            answers: [],
            topics: [],
          }),
        );
      }
      return Promise.resolve(jsonResponse({}));
    }) as unknown as typeof fetch;

    const instance = mount(App, { target: container });

    await vi.waitFor(() => {
      expect(container.textContent).toContain("100% Course");
    });
    expect(container.querySelector('nav[aria-label="Breadcrumb"]')).toBeNull();

    await navigate("/s/:subject", { params: { subject: "100%" } });
    await vi.waitFor(() => {
      const nav = container.querySelector('nav[aria-label="Breadcrumb"]');
      expect(nav?.textContent?.replace(/\s+/g, " ").trim()).toBe("/ 100%");
    });

    await navigate("/s/:subject/test", { params: { subject: "100%" }, search: { n: 5 } });
    await vi.waitFor(() => {
      const nav = container.querySelector('nav[aria-label="Breadcrumb"]');
      expect(nav?.textContent?.replace(/\s+/g, " ").trim()).toBe("/ 100% / Test");
    });
    const breadcrumbLink = container.querySelector('nav[aria-label="Breadcrumb"] a');
    expect(breadcrumbLink?.getAttribute("href")).toBe("/s/100%25");

    await navigate("/s/:subject/attempts/:id", { params: { subject: "PDSS", id: "42" } });
    await vi.waitFor(() => {
      const nav = container.querySelector('nav[aria-label="Breadcrumb"]');
      expect(nav?.textContent?.replace(/\s+/g, " ").trim()).toBe("/ PDSS / Result");
    });

    await navigate("/s/:subject/attempts/:id", { params: { subject: "PDSS", id: "abc" } });
    await vi.waitFor(() => {
      expect(container.textContent).toContain("Page not found");
    });
    expect(container.querySelector('nav[aria-label="Breadcrumb"]')).toBeNull();

    await unmount(instance);
  });
});

describe("createThemeStore", () => {
  afterEach(() => {
    localStorage.clear();
    document.documentElement.classList.remove("dark");
    document.head.querySelector('meta[name="theme-color"]')?.remove();
    vi.unstubAllGlobals();
  });

  it("keeps the theme-color meta on the page background so the phone status bar matches", () => {
    vi.stubGlobal(
      "matchMedia",
      vi.fn().mockImplementation(() => ({
        matches: false,
        media: "(prefers-color-scheme: dark)",
        addEventListener: () => {},
        removeEventListener: () => {},
      })),
    );
    const meta = document.createElement("meta");
    meta.name = "theme-color";
    meta.content = "#0b0d10";
    document.head.appendChild(meta);

    const store = createThemeStore();
    expect(meta.content).toBe("#fbfcfd");
    store.setMode("dark");
    expect(meta.content).toBe("#0b0d10");
    store.setMode("light");
    expect(meta.content).toBe("#fbfcfd");
  });

  it("persists mode, toggles dark class, and reacts to system preference changes", () => {
    const listeners: Array<(ev: MediaQueryListEvent) => void> = [];
    const removeSpy = vi.fn();
    vi.stubGlobal(
      "matchMedia",
      vi.fn().mockImplementation(() => ({
        matches: false,
        media: "(prefers-color-scheme: dark)",
        addEventListener: (_: string, cb: (ev: MediaQueryListEvent) => void) => {
          listeners.push(cb);
        },
        removeEventListener: removeSpy,
      })),
    );

    const store = createThemeStore();
    expect(store.mode).toBe("system");
    expect(store.resolved).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);

    expect(listeners).toHaveLength(1);
    listeners[0]({ matches: true } as MediaQueryListEvent);
    expect(store.resolved).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);

    store.setMode("light");
    expect(localStorage.getItem("groundly-theme")).toBe("light");
    expect(store.resolved).toBe("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);

    store.destroy();
    expect(removeSpy).toHaveBeenCalledTimes(1);
  });
});
