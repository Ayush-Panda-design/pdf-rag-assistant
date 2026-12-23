import { useState } from "react";
import type { FormEvent } from "react";

import { useGoogleLogin, useLogin, useSignup } from "../../api/auth";
import type { AuthConfig } from "../../api/types";
import { BrandMark, Icon } from "../../components/Icon";
import { describeError } from "../../lib/errors";
import { useDialog } from "../../lib/useDialog";
import type { SignInMode } from "./AuthContext";
import { GoogleButton } from "./GoogleButton";

interface Props {
  config: AuthConfig;
  initialMode: SignInMode;
  onClose: () => void;
}

export function SignInDialog({ config, initialMode, onClose }: Props) {
  useDialog(onClose);
  const [mode, setMode] = useState<SignInMode>(initialMode);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const login = useLogin();
  const signup = useSignup();
  const google = useGoogleLogin();

  const active = mode === "login" ? login : signup;
  const busy = login.isPending || signup.isPending || google.isPending;
  const error = active.error ?? google.error;
  const signingUp = mode === "signup";

  function switchMode() {
    login.reset();
    signup.reset();
    google.reset();
    setPassword("");
    setMode(signingUp ? "login" : "signup");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (signingUp) signup.mutate({ email, password, name });
    else login.mutate({ email, password });
  }

  return (
    <div
      className="auth-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="auth-card" role="dialog" aria-modal="true" aria-labelledby="auth-title">
        <button type="button" className="icon-button auth-close" aria-label="Close" onClick={onClose}>
          <Icon name="close" />
        </button>
        <div className="auth-logo">
          <BrandMark />
        </div>
        <h2 id="auth-title" className="auth-title">
          {signingUp ? "Create your account" : "Welcome back"}
        </h2>
        <p className="auth-subtitle">
          {signingUp
            ? "Chat with your PDFs and draft letters from them."
            : "Sign in to ask about the rules and prepare letters."}
        </p>

        <form className="auth-form" onSubmit={submit} noValidate>
          {signingUp && (
            <div className="auth-field">
              <label htmlFor="auth-name">Name</label>
              <input
                id="auth-name"
                type="text"
                autoComplete="name"
                maxLength={80}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </div>
          )}
          <div className="auth-field">
            <label htmlFor="auth-email">Email address</label>
            <input
              id="auth-email"
              type="email"
              autoComplete="email"
              inputMode="email"
              required
              autoFocus
              value={email}
              onChange={(event) => setEmail(event.target.value)}
            />
          </div>
          <div className="auth-field">
            <label htmlFor="auth-password">Password</label>
            <div className="auth-password">
              <input
                id="auth-password"
                type={showPassword ? "text" : "password"}
                autoComplete={signingUp ? "new-password" : "current-password"}
                required
                maxLength={128}
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                aria-describedby={signingUp ? "auth-password-hint" : undefined}
              />
              <button
                type="button"
                className="auth-toggle"
                aria-pressed={showPassword}
                onClick={() => setShowPassword((shown) => !shown)}
              >
                {showPassword ? "Hide" : "Show"}
              </button>
            </div>
            {signingUp && (
              <p id="auth-password-hint" className="auth-hint">
                At least {config.password_min_length} characters.
              </p>
            )}
          </div>

          {error && (
            <p className="auth-error" role="alert">
              {describeError(error).message}
            </p>
          )}

          <button
            type="submit"
            className="auth-submit"
            disabled={busy || !email.trim() || !password}
          >
            {busy ? "Please wait…" : signingUp ? "Create account" : "Continue"}
          </button>
        </form>

        <p className="auth-switch">
          {signingUp ? "Already have an account?" : "Don't have an account?"}{" "}
          <button type="button" className="auth-link" onClick={switchMode}>
            {signingUp ? "Sign in" : "Sign up"}
          </button>
        </p>

        {config.google_client_id && (
          <>
            <div className="auth-divider" role="separator">
              <span>OR</span>
            </div>
            <GoogleButton
              clientId={config.google_client_id}
              disabled={busy}
              onCredential={(credential) => google.mutate(credential)}
            />
          </>
        )}
        <button type="button" className="auth-link auth-stay" onClick={onClose}>
          Stay logged out
        </button>
      </div>
    </div>
  );
}
