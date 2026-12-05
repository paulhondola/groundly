import { QueryClient } from "@tanstack/svelte-query";
import { flushSync, mount, unmount } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vite-plus/test";
import QueryHarness from "../../views/__tests__/QueryHarness.svelte";
import SubjectsView from "../../views/SubjectsView.svelte";
import BackupCard from "../BackupCard.svelte";
import RestoreDialog from "../RestoreDialog.svelte";

type Call = { method: string; path: string; body: unknown };

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const INFO = {
  dir: null as string | null,
  auto: false,
  suggested_dir: null as string | null,
  courses: 3,
  running: false,
  error: null,
  last: null as unknown,
};

describe("backup UI", () => {
  const originalFetch = globalThis.fetch;
  let container: HTMLDivElement;
  let calls: Call[];
  let routes: Record<string, (body: unknown) => Response>;
  let unmounts: Array<() => void>;

  function mountIt(component: unknown, props: Record<string, unknown> = {}) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const instance = mount(QueryHarness, {
      target: container,
      props: { client: qc, component: component as never, props },
    });
    unmounts.push(() => void unmount(instance));
    flushSync();
  }

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    calls = [];
    unmounts = [];
    routes = {};
    globalThis.fetch = vi.fn().mockImplementation(async (input: Request) => {
      const url = new URL(input.url);
      const text = input.method === "GET" ? "" : await input.text();
      const body = text ? JSON.parse(text) : undefined;
      calls.push({ method: input.method, path: url.pathname, body });
      const handler = routes[input.method + " " + url.pathname];
      return handler ? handler(body) : json({});
    }) as unknown as typeof fetch;
  });

  afterEach(() => {
    unmounts.forEach((u) => u());
    container.remove();
    document.body.innerHTML = "";
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  const button = (label: string) =>
    [...document.querySelectorAll("button")].find((b) => b.textContent?.trim().startsWith(label));

  it("popover shows last backup, statement with course count, and both buttons", async () => {
    routes["GET /api/backup"] = () =>
      json({
        ...INFO,
        dir: "/d",
        last: { finished_at: "2026-12-01T10:00:00Z", ok: true, error: null, blocked_machine: null },
      });
    mountIt(BackupCard, { onrestore: () => {} });
    await vi.waitFor(() => expect(container.textContent).toContain("Last backup"));
    expect(container.textContent).toContain(
      "All 3 courses, your test history and settings. Paired devices and models are left out.",
    );
    expect(button("Back up now")).toBeTruthy();
    expect(button("Restore…")).toBeTruthy();
  });

  it("Back up now on 409 foreign_backup asks, then resends replace_foreign: true", async () => {
    routes["GET /api/backup"] = () => json({ ...INFO, dir: "/d" });
    routes["POST /api/backup/run"] = (body) =>
      (body as { replace_foreign: boolean }).replace_foreign
        ? json({ started: true }, 202)
        : json(
            {
              error: "foreign_backup",
              machine: "paul-mbp",
              courses: 9,
              created_at: "2026-12-01T10:00:00Z",
            },
            409,
          );
    mountIt(BackupCard, { onrestore: () => {} });
    await vi.waitFor(() => expect(button("Back up now")?.disabled).toBe(false));
    button("Back up now")!.click();
    await vi.waitFor(() =>
      expect(container.textContent).toContain(
        "this folder holds a backup from paul-mbp, 9 courses",
      ),
    );
    expect(container.textContent).toContain("replace it with this computer's 3 courses?");
    button("Replace")!.click();
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.path === "/api/backup/run").map((c) => c.body)).toEqual([
        { replace_foreign: false },
        { replace_foreign: true },
      ]),
    );
  });

  it("hourly switch is disabled until a folder is saved", async () => {
    routes["GET /api/backup"] = () => json(INFO);
    mountIt(BackupCard, { onrestore: () => {} });
    await vi.waitFor(() => expect(container.querySelector('[role="switch"]')).not.toBeNull());
    expect((container.querySelector('[role="switch"]') as HTMLInputElement).disabled).toBe(true);
  });

  it("suggested Drive folder fills the empty field", async () => {
    routes["GET /api/backup"] = () => json({ ...INFO, suggested_dir: "/Drive/My Drive/Groundly" });
    mountIt(BackupCard, { onrestore: () => {} });
    await vi.waitFor(() =>
      expect(
        (container.querySelector("input[type=text], input:not([type])") as HTMLInputElement)?.value,
      ).toBe("/Drive/My Drive/Groundly"),
    );
  });

  const inspected = {
    machine: "<img src=x onerror=alert(1)>",
    created_at: "2026-12-01T10:00:00Z",
    problems: [],
    courses: [
      { name: "fresh", status: "new", bytes: 2000, tests: 4, pin_matches: true },
      { name: "old", status: "exists", bytes: 5000, tests: null, pin_matches: true },
    ],
  };

  async function openAndRead() {
    routes["POST /api/restore/inspect"] = () => json(inspected);
    mountIt(RestoreDialog, { open: true });
    await vi.waitFor(() => expect(document.querySelector("textarea")).not.toBeNull());
    const area = document.querySelector("textarea")!;
    area.value = "/b";
    area.dispatchEvent(new Event("input", { bubbles: true }));
    flushSync();
    button("Read")!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("fresh"));
  }

  it("restore dialog says it is reading while Read runs", async () => {
    let answer!: (r: Response) => void;
    routes["POST /api/restore/inspect"] = () =>
      new Promise<Response>((resolve) => (answer = resolve)) as unknown as Response;
    mountIt(RestoreDialog, { open: true });
    await vi.waitFor(() => expect(document.querySelector("textarea")).not.toBeNull());
    const area = document.querySelector("textarea")!;
    area.value = "/b";
    area.dispatchEvent(new Event("input", { bubbles: true }));
    flushSync();
    button("Read")!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Reading the backup…"));
    answer(json(inspected));
    await vi.waitFor(() => expect(document.body.textContent).toContain("fresh"));
    expect(document.body.textContent).not.toContain("Reading the backup…");
  });

  it("restore dialog ticks new courses, leaves existing unticked, and confirms replacement", async () => {
    routes["POST /api/restore"] = () => json({ started: true }, 202);
    routes["GET /api/restore"] = () =>
      json({
        running: false,
        current: null,
        restored: ["fresh", "old"],
        skipped: {},
        failed: {},
        error: null,
      });
    await openAndRead();
    const boxes = [...document.querySelectorAll<HTMLInputElement>('li input[type="checkbox"]')];
    expect(boxes.map((b) => b.checked)).toEqual([true, false]);
    expect(button("Restore 1 course")).toBeTruthy();
    expect(document.body.textContent).not.toContain("Replacing deletes");
    boxes[1]!.click();
    flushSync();
    expect(document.body.textContent).toContain(
      "Replacing deletes this course's questions and test history on this computer.",
    );
    button("Restore 2 courses")!.click();
    await vi.waitFor(() => expect(button("Replace and restore")).toBeTruthy());
    expect(calls.some((c) => c.path === "/api/restore" && c.method === "POST")).toBe(false);
    button("Replace and restore")!.click();
    await vi.waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.path === "/api/restore")?.body).toEqual({
        courses: ["fresh", "old"],
        replace: ["old"],
        restore_config: false,
      }),
    );
    await vi.waitFor(() => expect(document.body.textContent).toContain("Restored 2 courses."));
  });

  it("machine name and causes render as text, never HTML", async () => {
    routes["POST /api/restore"] = () => json({ started: true }, 202);
    routes["GET /api/restore"] = () =>
      json({
        running: false,
        current: null,
        restored: [],
        skipped: {},
        failed: { "<b id=x>fresh</b>": "<img src=y onerror=alert(2)>" },
        error: null,
      });
    await openAndRead();
    expect(document.body.textContent).toContain("<img src=x onerror=alert(1)>");
    button("Restore 1 course")!.click();
    await vi.waitFor(() =>
      expect(document.body.textContent).toContain("<img src=y onerror=alert(2)>"),
    );
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("#x")).toBeNull();
  });

  it("empty courses page offers Restore from backup", async () => {
    const { authStore } = await import("../../auth.svelte");
    expect(authStore.access).toBe("loopback");
    routes["GET /api/subjects"] = () => json([]);
    mountIt(SubjectsView);
    await vi.waitFor(() => expect(button("Restore from backup")).toBeTruthy());
  });

  it("empty page keeps the restore summary open after subjects fill in", async () => {
    let restored = false;
    routes["GET /api/subjects"] = () =>
      json(
        restored
          ? [{ subject: "fresh", title: "", has_tree: false, error: null, can_map: true }]
          : [],
      );
    routes["POST /api/restore/inspect"] = () => json(inspected);
    routes["POST /api/restore"] = () => {
      restored = true;
      return json({ started: true }, 202);
    };
    routes["GET /api/restore"] = () =>
      json({
        running: false,
        current: null,
        restored: ["fresh"],
        skipped: { old: "cause-xyz" },
        failed: {},
        error: null,
      });
    mountIt(SubjectsView);
    await vi.waitFor(() => expect(button("Restore from backup")).toBeTruthy());
    button("Restore from backup")!.click();
    await vi.waitFor(() => expect(document.querySelector("textarea")).not.toBeNull());
    const area = document.querySelector("textarea")!;
    area.value = "/b";
    area.dispatchEvent(new Event("input", { bubbles: true }));
    flushSync();
    button("Read")!.click();
    await vi.waitFor(() => expect(button("Restore 1 course")).toBeTruthy());
    button("Restore 1 course")!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Skipped old: cause-xyz"));
    await vi.waitFor(() => expect(container.textContent).not.toContain("No subjects yet"));
    expect(document.body.textContent).toContain("Restored 1 course.");
    expect(document.body.textContent).toContain("Skipped old: cause-xyz");
  });
});
