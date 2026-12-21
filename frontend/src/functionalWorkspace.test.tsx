import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { setCsrf } from "./api";
import { FunctionalWorkspace } from "./functional/FunctionalWorkspace";
import type { AccessMe } from "./access/model";
import type { Catalog } from "./Projects";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const catalog = { projects: [{ project_id: "P1", name: "Golf" }] } as unknown as Catalog;
const me = { account: { name: "Su" }, memberships: [], capabilities: { projects: [], organization: [] } } as unknown as AccessMe;
const environment = (current: boolean) => ({
  environment_id: "TE-1", project_id: "P1", name: "Golf staging", type: "staging", base_url: "https://golf.example",
  scope: { paths: ["/"] }, allowed_writes: [], auth: { method: "none" }, read_only: true,
  authorization: { state: current ? "authorized" : "pending", current },
});

function serve(calls: string[], current: boolean, connection: object) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push((init?.method ?? "GET") + " " + url);
    if (url.includes("/environments/TE-1/connect")) return reply({ environment_id: "TE-1", ...connection });
    if (url.includes("/environments/TE-1/validate")) return reply({ ok: true, checks: [{ name: "Type", ok: true, detail: "staging" }] });
    if (url.includes("/environments")) return reply({ types: ["staging"], environments: [environment(current)] });
    if (url.includes("/functional-tests/sessions")) return reply({ unavailable: "", scenarios: [], investigate: false, sessions: [], autonomous: true, cost_limit: 1 });
    return reply({});
  }));
}

describe("AI Functional Testing workspace", () => {
  it("checks a chosen application and says what is wrong when it cannot be reached", async () => {
    const calls: string[] = [];
    serve(calls, true, { state: "tunnel_sign_in", ok: false, message: "The Dev Tunnel asks for a sign-in." });
    render(<FunctionalWorkspace me={me} catalog={catalog}
      held={new Set(["functional_tests.run_all", "testing_environments.read", "testing_environments.manage"])} />);
    fireEvent.change(await screen.findByLabelText("Application"), { target: { value: "TE-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Validate Connection" }));
    expect(await screen.findByText("The Dev Tunnel asks for a sign-in.")).toBeTruthy();
    expect(calls.some((c) => c.startsWith("POST") && c.endsWith("/environments/TE-1/connect"))).toBe(true);
    expect(screen.getByText(/Browser emulation is not native mobile/)).toBeTruthy();
    // Devices that are not built are shown as unavailable, never as working options.
    expect(screen.getByRole("option", { name: /iPhone.*not available yet/ })).toHaveProperty("disabled", true);
  });

  it("does not start testing on an application that is not authorized", async () => {
    serve([], false, {});
    render(<FunctionalWorkspace me={me} catalog={catalog}
      held={new Set(["functional_tests.run_all", "testing_environments.read"])} />);
    fireEvent.change(await screen.findByLabelText("Application"), { target: { value: "TE-1" } });
    expect(await screen.findByText(/not currently authorized/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Run Functional Testing" })).toBeNull();
  });

  it("offers a person without execution access the results and an honest explanation, not a run button", async () => {
    serve([], true, {});
    render(<FunctionalWorkspace me={me} catalog={catalog} held={new Set(["functional_tests.read"])} />);
    expect(await screen.findByText(/needs the\s+Organization Super User/)).toBeTruthy();
    expect(screen.queryByLabelText("Application")).toBeNull();
  });
});
