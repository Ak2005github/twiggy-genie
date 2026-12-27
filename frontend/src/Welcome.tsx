import { type FormEvent, useState } from "react";
import { type Profile, api } from "./api";
import { Bill } from "./parts";
import { ProfileFields, readProfile } from "./ProfileForm";

export function Welcome({ onIn }: { onIn: (me: Profile) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function enter(action: () => Promise<Profile>) {
    setBusy(true);
    setError("");
    try {
      onIn(await action());
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    if (mode === "signup") return enter(() => api.signup(readProfile(form)));
    return enter(() => api.login(Object.fromEntries(new FormData(form))));
  }

  return (
    <main className="welcome">
      <section className="pitch">
        <p className="wordmark">Twiggy</p>
        <h1>“Something spicy under ₹300, here in 30 minutes. No peanuts, I’m vegetarian.”</h1>
        <p>
          Say it like that. Genie finds the dish, writes the bill, and orders only after you say
          yes.
        </p>
        <Bill
          title="Sweet Corner 85"
          lines={[{ key: "1", name: "Mysore Masala Dosa (Regular)", quantity: 1, amount: 272 }]}
          total={272}
          foot={<p>About 20 minutes</p>}
        />
      </section>
      <section className="entry">
        <form onSubmit={submit}>
          <h2>{mode === "login" ? "Log in" : "Create your account"}</h2>
          <label>
            Email
            <input name="email" type="email" required autoComplete="email" />
          </label>
          <label>
            Password
            <input
              name="password"
              type="password"
              required
              minLength={mode === "signup" ? 8 : 1}
              autoComplete={mode === "signup" ? "new-password" : "current-password"}
            />
          </label>
          {mode === "signup" && <ProfileFields />}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <button className="main" disabled={busy}>
            {mode === "login" ? "Log in" : "Create account"}
          </button>
        </form>
        <p>
          {mode === "login" ? "New to Twiggy? " : "Already have an account? "}
          <button
            className="link"
            onClick={() => {
              setMode(mode === "login" ? "signup" : "login");
              setError("");
            }}
          >
            {mode === "login" ? "Create an account" : "Log in"}
          </button>
        </p>
        <p>
          Just looking?{" "}
          <button className="link" disabled={busy} onClick={() => enter(api.demo)}>
            Try a demo account
          </button>
        </p>
      </section>
    </main>
  );
}
