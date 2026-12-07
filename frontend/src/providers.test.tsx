import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Settings } from "./Settings";
import type { Prefs } from "./api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const providers = [
  {
    provider: "groq",
    label: "Groq",
    base_url: "https://api.groq.com/openai/v1",
    local: false,
    configured: true,
    model: "openai/gpt-oss-120b",
    output_mode: "json_object",
    discovery: true,
  },
  {
    provider: "openai",
    label: "OpenAI",
    base_url: "https://api.openai.com/v1",
    local: false,
    configured: false,
    model: "",
    output_mode: "json_object",
    discovery: true,
  },
  {
    provider: "lmstudio",
    label: "LM Studio",
    base_url: "http://127.0.0.1:1234/v1",
    local: true,
    configured: true,
    model: "local-model",
    output_mode: "json_object",
    discovery: true,
  },
];

const prefs: Prefs = {
  model: "openai/gpt-oss-120b",
  provider: "groq",
  provider_label: "Groq",
  base_url: "https://api.groq.com/openai/v1",
  output_mode: "json_object",
  models: { groq: "openai/gpt-oss-120b", lmstudio: "local-model" },
  providers,
  configured: true,
  local: false,
  beam_size: 5,
  vad_filter: true,
  speech_model: "small",
  device: "cpu",
  compute: "int8",
  max_files: 10,
  max_file_mb: 100,
  max_total_mb: 250,
};

type Call = [string, RequestInit | undefined];

function stubFetch(handler: (path: string) => unknown) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((path: string, options?: RequestInit) => {
      calls.push([path, options]);
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve(handler(path)),
      });
    }),
  );
  return calls;
}

const discovered = {
  provider: "groq",
  models: ["openai/gpt-oss-120b", "llama-3.3-70b"],
  reachable: true,
  source: "discovery",
  detail: "",
};

it("lists providers by group, marks unconfigured ones and discovers models", async () => {
  stubFetch(() => discovered);
  render(<Settings prefs={prefs} save={() => {}} />);
  const radios = screen.getAllByRole("radio") as HTMLInputElement[];
  expect(radios.map((r) => r.value)).toEqual(["groq", "openai", "lmstudio"]);
  expect(screen.getByText("Cloud providers")).toBeTruthy();
  expect(screen.getAllByText("Local inference").length).toBeGreaterThan(0);
  expect(screen.getAllByText(/api\.groq\.com/).length).toBeGreaterThan(0);
  expect(screen.getByText("Not configured")).toBeTruthy();
  await waitFor(() => {
    const models = screen.getByLabelText("Model") as HTMLSelectElement;
    expect([...models.options].map((o) => o.value)).toContain("llama-3.3-70b");
  });
  // Credentials are never displayed, only whether one exists on the server.
  expect(document.body.textContent).not.toMatch(/gsk_|sk-/);
  expect(screen.getByText("Configured on the server")).toBeTruthy();
});

it("falls back to manual model entry when discovery is unavailable", async () => {
  stubFetch(() => ({
    provider: "groq",
    models: [],
    reachable: true,
    source: "manual",
    detail: "This provider listed no models. Enter one manually.",
  }));
  render(<Settings prefs={prefs} save={() => {}} />);
  await waitFor(() => expect(screen.getByText(/Enter one manually/)).toBeTruthy());
  const input = screen.getByLabelText("Model") as HTMLInputElement;
  expect(input.tagName).toBe("INPUT");
  fireEvent.change(input, { target: { value: "-bad model" } });
  expect(screen.getByText(/Start with a letter or number/)).toBeTruthy();
  expect((screen.getByRole("button", { name: "Test Connection" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(input, { target: { value: "manual-model" } });
  expect(input.value).toBe("manual-model");
  expect((screen.getByRole("button", { name: "Save Configuration" }) as HTMLButtonElement).disabled).toBe(false);
});

it("switches to a local provider, remembers its model and reports reachability", async () => {
  stubFetch((path) =>
    path.includes("lmstudio")
      ? { provider: "lmstudio", models: ["local-model"], reachable: true, source: "discovery", detail: "" }
      : discovered,
  );
  render(<Settings prefs={prefs} save={() => {}} />);
  fireEvent.click(screen.getByRole("radio", { name: /LM Studio/ }));
  await waitFor(() => expect(screen.getByText("Local server reachable")).toBeTruthy());
  expect((screen.getByLabelText("Model") as HTMLSelectElement).value).toBe("local-model");
  expect(screen.getByText("No key required")).toBeTruthy();
});

it("reports an unreachable local server without inventing a status", async () => {
  stubFetch((path) =>
    path.includes("lmstudio")
      ? { provider: "lmstudio", models: [], reachable: false, source: "manual", detail: "Could not reach the local server." }
      : discovered,
  );
  render(<Settings prefs={prefs} save={() => {}} />);
  fireEvent.click(screen.getByRole("radio", { name: /LM Studio/ }));
  await waitFor(() => expect(screen.getByText("Local server not reachable")).toBeTruthy());
  expect(screen.queryByText("Local server reachable")).toBeNull();
});

it("blocks saving and testing a provider without a server credential", async () => {
  stubFetch(() => ({ provider: "openai", models: [], reachable: false, source: "manual", detail: "Not configured." }));
  render(<Settings prefs={prefs} save={() => {}} />);
  fireEvent.click(screen.getByRole("radio", { name: /OpenAI/ }));
  await waitFor(() => expect(screen.getByText(/OpenAI is not configured on the server/)).toBeTruthy());
  expect((screen.getByRole("button", { name: "Save Configuration" }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: "Test Connection" }) as HTMLButtonElement).disabled).toBe(true);
});

it("tests the selected provider without saving or changing the active provider", async () => {
  const calls = stubFetch((path) =>
    path === "/api/settings/test"
      ? {
          status: "connected",
          provider: "lmstudio",
          model: "local-model",
          local: true,
          connectivity: "ok",
          structured_output: "ok",
          detail: "",
        }
      : path.includes("lmstudio")
        ? { provider: "lmstudio", models: ["local-model"], reachable: true, source: "discovery", detail: "" }
        : discovered,
  );
  const saved: Prefs[] = [];
  render(<Settings prefs={prefs} save={(p) => saved.push(p)} />);
  fireEvent.click(screen.getByRole("radio", { name: /LM Studio/ }));
  await waitFor(() => expect(screen.getByText("Local server reachable")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Test Connection" }));
  await waitFor(() =>
    expect(screen.getByRole("status").textContent).toContain("Structured output is supported"),
  );
  const test = calls.find(([path]) => path === "/api/settings/test")!;
  expect(JSON.parse(String(test[1]?.body))).toEqual({ provider: "lmstudio", model: "local-model" });
  expect(calls.some(([, o]) => o?.method === "PUT")).toBe(false);
  expect(saved).toHaveLength(0);
  expect(screen.getByText("Supported")).toBeTruthy();
  // The active configuration panel still shows the saved provider.
  expect(screen.getByText("Groq", { selector: "dd" })).toBeTruthy();
});

it("saves only provider, model and speech preferences", async () => {
  const calls = stubFetch((path) =>
    path === "/api/settings" ? { ...prefs, model: "llama-3.3-70b" } : discovered,
  );
  const saved: Prefs[] = [];
  render(<Settings prefs={prefs} save={(p) => saved.push(p)} />);
  const save = screen.getByRole("button", { name: "Save Configuration" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true);
  await waitFor(() => expect(screen.getByRole("option", { name: "llama-3.3-70b" })).toBeTruthy());
  fireEvent.change(screen.getByLabelText("Model"), { target: { value: "llama-3.3-70b" } });
  fireEvent.click(save);
  await waitFor(() => expect(saved).toHaveLength(1));
  const put = calls.find(([, o]) => o?.method === "PUT")!;
  expect(JSON.parse(String(put[1]?.body))).toEqual({
    provider: "groq",
    model: "llama-3.3-70b",
    beam_size: 5,
    vad_filter: true,
  });
  expect(String(put[1]?.body)).not.toContain("base_url");
  expect(screen.getByRole("status").textContent).toMatch(/New analyses use Groq/);
});

it("reports a provider that connects but cannot produce structured output", async () => {
  stubFetch((path) =>
    path === "/api/settings/test"
      ? {
          status: "connected",
          provider: "groq",
          model: "openai/gpt-oss-120b",
          local: false,
          connectivity: "ok",
          structured_output: "unsupported",
          detail: "The provider returned invalid structured output.",
        }
      : discovered,
  );
  render(<Settings prefs={prefs} save={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Test Connection" }));
  await waitFor(() => {
    const text = screen.getByRole("status").textContent ?? "";
    expect(text).toContain("structured output is not supported");
    expect(text).toContain("invalid structured output");
  });
  expect(screen.getByText("Not supported")).toBeTruthy();
});
