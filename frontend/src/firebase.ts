/**
 * Firebase client for federated sign-in.
 *
 * Only the Authentication module is used; the SDK is imported on demand so the sign-in screen
 * does not pay for it when no provider is configured. Persistence is in-memory, so no Firebase
 * credential survives a reload: the QCOE session cookie is the only thing that signs a user in.
 *
 * The values below are the public Firebase web configuration (identifiers, not secrets). The
 * service-account key stays on the server, and no ID token is ever written to browser storage.
 */
import type { Auth, AuthProvider, UserCredential } from "firebase/auth";

export type ProviderKey = "google" | "microsoft";

const config = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY,
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN,
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
  storageBucket: import.meta.env.VITE_FIREBASE_STORAGE_BUCKET,
  messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID,
  appId: import.meta.env.VITE_FIREBASE_APP_ID,
};

/** True when this build carries the Firebase web configuration it needs. */
export const clientConfigured = Boolean(config.apiKey && config.authDomain && config.projectId);

let client: Promise<Auth> | null = null;

async function auth(): Promise<Auth> {
  if (!client)
    client = (async () => {
      const [{ initializeApp, getApps }, authModule] = await Promise.all([
        import("firebase/app"),
        import("firebase/auth"),
      ]);
      const app = getApps()[0] ?? initializeApp(config);
      const instance = authModule.getAuth(app);
      await authModule.setPersistence(instance, authModule.inMemoryPersistence);
      instance.useDeviceLanguage();
      return instance;
    })();
  return client;
}

async function providerFor(key: ProviderKey): Promise<AuthProvider> {
  const { GoogleAuthProvider, OAuthProvider } = await import("firebase/auth");
  if (key === "google") {
    const google = new GoogleAuthProvider();
    // Always ask which account to use rather than reusing whatever the browser remembers.
    google.setCustomParameters({ prompt: "select_account" });
    return google;
  }
  const microsoft = new OAuthProvider("microsoft.com");
  const tenant = import.meta.env.VITE_MICROSOFT_TENANT_ID;
  // The tenant is a hint to the sign-in page only; the server is the security boundary.
  microsoft.setCustomParameters({ prompt: "select_account", ...(tenant ? { tenant } : {}) });
  return microsoft;
}

/** Thrown when the user closed the popup; callers stay silent for it. */
export class Cancelled extends Error {}

/** Thrown when the email already belongs to another provider on the same Firebase user. */
export class NeedsLinking extends Error {
  constructor(readonly existing: string) {
    super(
      "That email address is already registered with a different sign-in method. Sign in with " +
        "the original method first, then add this one in Account & Security.",
    );
  }
}

const QUIET = new Set([
  "auth/popup-closed-by-user",
  "auth/cancelled-popup-request",
  "auth/user-cancelled",
]);

const MESSAGES: Record<string, string> = {
  "auth/popup-blocked": "Your browser blocked the sign-in window. Allow pop-ups and try again.",
  "auth/operation-not-allowed": "That sign-in method is not enabled for this workspace.",
  "auth/unauthorized-domain": "This address is not an authorized Firebase sign-in domain.",
  "auth/user-disabled": "That account is disabled.",
  "auth/network-request-failed": "Could not reach the sign-in service. Check your connection.",
  "auth/invalid-api-key": "Firebase sign-in is not configured correctly in this build.",
  "auth/configuration-not-found": "Firebase sign-in is not configured for this project.",
};

function code(error: unknown) {
  return typeof error === "object" && error && "code" in error ? String(error.code) : "";
}

/**
 * Run a provider popup and return a fresh Firebase ID token.
 *
 * The token is returned to the caller and sent straight to the server; it is never stored.
 */
export async function federatedToken(key: ProviderKey): Promise<string> {
  const instance = await auth();
  const { signInWithPopup, signOut } = await import("firebase/auth");
  let credential: UserCredential;
  try {
    credential = await signInWithPopup(instance, await providerFor(key));
  } catch (error) {
    const reason = code(error);
    if (QUIET.has(reason)) throw new Cancelled("Sign-in was cancelled.");
    if (reason === "auth/account-exists-with-different-credential") {
      const email =
        typeof error === "object" && error && "customData" in error
          ? String((error.customData as { email?: string })?.email ?? "")
          : "";
      throw new NeedsLinking(email);
    }
    throw new Error(MESSAGES[reason] ?? "That sign-in could not be completed. Try again.");
  }
  try {
    return await credential.user.getIdToken(true);
  } finally {
    // The Firebase session has done its job; only the QCOE cookie keeps the user signed in.
    await signOut(instance).catch(() => {});
  }
}
