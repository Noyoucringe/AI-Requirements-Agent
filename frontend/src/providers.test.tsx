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

function dialog() {
  HTMLDialogElement.prototype.showModal = vi.fn();
  HTMLDialogElement.prototype.close = vi.fn();
}

it("lists providers, marks unconfigured ones and shows the endpoint kind", async () => {
  dialog();
  stubFetch(() => ({
    provider: "groq",
    models: ["openai/gpt-oss-120b", "llama-3.3-70b"],
    reachable: true,
    source: "discovery",
    detail: "",
  }));
  render(<Settings prefs={prefs} save={() => {}} close={() => {}} />);
  const select = screen.getByLabelText("Provider") as HTMLSelectElement;
  expect([...select.options].map((o) => o.text)).toEqual([
    "Groq",
    "OpenAI (not configured)",
    "LM Studio",
  ]);
  expect(screen.getByText("Cloud provider")).toBeTruthy();
  expect(screen.getByText(/api\.groq\.com/)).toBeTruthy();
  await waitFor(() => {
    const models = screen.getByLabelText("Model") as HTMLSelectElement;
    expect([...models.options].map((o) => o.value)).toContain("llama-3.3-70b");
  });
});

it("falls back to manual model entry when discovery is unavailable", async () => {
  dialog();
  stubFetch(() => ({
    provider: "groq",
    models: [],
    reachable: false,
    source: "manual",
    detail: "This provider listed no models. Enter one manually.",
  }));
  render(<Settings prefs={prefs} save={() => {}} close={() => {}} />);
  await waitFor(() => {
    expect(screen.getByText(/Enter one manually/)).toBeTruthy();
  });
  const input = screen.getByLabelText("Model") as HTMLInputElement;
  expect(input.tagName).toBe("INPUT");
  fireEvent.change(input, { target: { value: "manual-model" } });
  expect(input.value).toBe("manual-model");
});

it("switches to a local provider and remembers its model", async () => {
  dialog();
  stubFetch(() => ({
    provider: "lmstudio",
    models: [],
    reachable: true,
    source: "manual",
    detail: "",
  }));
  render(<Settings prefs={prefs} save={() => {}} close={() => {}} />);
  fireEvent.change(screen.getByLabelText("Provider"), {
    target: { value: "lmstudio" },
  });
  await waitFor(() => {
    expect(screen.getByText("Local inference")).toBeTruthy();
  });
  expect((screen.getByLabelText("Model") as HTMLInputElement).value).toBe("local-model");
  expect(screen.getByText("No key required")).toBeTruthy();
});

it("blocks saving for a provider without a server credential", async () => {
  dialog();
  stubFetch(() => ({
    provider: "openai",
    models: [],
    reachable: false,
    source: "manual",
    detail: "Not configured. Add this provider's API key to the local .env file.",
  }));
  render(<Settings prefs={prefs} save={() => {}} close={() => {}} />);
  fireEvent.change(screen.getByLabelText("Provider"), {
    target: { value: "openai" },
  });
  await waitFor(() => {
    expect(screen.getByText(/API key needed in the server/)).toBeTruthy();
  });
  expect((screen.getByRole("button", { name: "Save configuration", hidden: true }) as HTMLButtonElement).disabled).toBe(
    true,
  );
});

it("saves the selected provider and reports structured-output support", async () => {
  dialog();
  const saved: Prefs[] = [];
  const calls = stubFetch((path) =>
    path.includes("/settings/test")
      ? {
          status: "connected",
          provider: "groq",
          model: "openai/gpt-oss-120b",
          local: false,
          connectivity: "ok",
          structured_output: "ok",
          detail: "",
        }
      : path.includes("/settings/models")
        ? { provider: "groq", models: [], reachable: true, source: "manual", detail: "" }
        : prefs,
  );
  render(<Settings prefs={prefs} save={(p) => saved.push(p)} close={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Save and test connection", hidden: true }));
  await waitFor(() => {
    expect(screen.getByRole("status", { hidden: true }).textContent).toContain("Structured output is supported");
  });
  const put = calls.find(([, options]) => options?.method === "PUT");
  expect(put).toBeTruthy();
  expect(JSON.parse(String(put?.[1]?.body))).toEqual({
    provider: "groq",
    model: "openai/gpt-oss-120b",
    beam_size: 5,
    vad_filter: true,
  });
  expect(String(put?.[1]?.body)).not.toContain("base_url");
  expect(saved).toHaveLength(1);
});

it("reports a provider that connects but cannot produce structured output", async () => {
  dialog();
  stubFetch((path) =>
    path.includes("/settings/test")
      ? {
          status: "connected",
          provider: "groq",
          model: "openai/gpt-oss-120b",
          local: false,
          connectivity: "ok",
          structured_output: "unsupported",
          detail: "The provider returned invalid structured output.",
        }
      : path.includes("/settings/models")
        ? { provider: "groq", models: [], reachable: true, source: "manual", detail: "" }
        : prefs,
  );
  render(<Settings prefs={prefs} save={() => {}} close={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Save and test connection", hidden: true }));
  await waitFor(() => {
    const text = screen.getByRole("status", { hidden: true }).textContent ?? "";
    expect(text).toContain("structured output is not supported");
    expect(text).toContain("invalid structured output");
  });
});
