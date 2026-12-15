export const ACCOUNT_KEY = "studio-account";

/** Forget what the previous account left in this browser: its address and its active project. */
export function forgetPreviousAccount() {
  window.history.replaceState(null, "", window.location.pathname + window.location.search);
  localStorage.removeItem("studio-project");
}
