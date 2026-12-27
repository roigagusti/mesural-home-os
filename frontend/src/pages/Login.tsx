import { FormEvent, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeOff, Lock } from "../components/Icon";
import { api, ApiError } from "../lib/api";

/** Only same-site OAuth consent requests may be resumed after login (prevents open redirects). */
export function safeNext(raw: string | null): string | null {
  if (!raw || !raw.startsWith("/oauth/authorize?") || raw.startsWith("//")) return null;
  return raw;
}

export function Login() {
  const qc = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const next = safeNext(new URLSearchParams(window.location.search).get("next"));

  const login = useMutation({
    mutationFn: () => api.login(username, password),
    onSuccess: async () => {
      if (next) {
        window.location.assign(next);
        return;
      }
      await qc.invalidateQueries({ queryKey: ["me"] });
    },
  });

  const error = login.error instanceof ApiError
    ? login.error.status === 429 ? "Massa intents. Torna-ho a provar més tard."
      : login.error.status === 401 ? "Usuari o contrasenya incorrectes."
      : "No s'ha pogut iniciar la sessió."
    : login.error ? "No s'ha pogut iniciar la sessió." : null;

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!username || !password) return;
    login.mutate();
  }

  return (
    <main className="grid min-h-full place-items-center bg-paper px-5 py-10 text-ink">
      <div className="w-full max-w-[360px]">
        <div className="mx-auto grid size-12 place-items-center rounded-2xl bg-surface shadow-sm" aria-hidden="true">
          <Lock className="size-5 text-ink-soft" />
        </div>
        <h1 className="mt-6 text-center text-[22px] font-semibold tracking-[-0.02em]">Mesural Home</h1>
        <p className="mt-1.5 text-center text-[14px] text-ink-soft">Inicia sessió per continuar</p>

        <form onSubmit={submit} className="mt-8 space-y-4" noValidate>
          <label className="block">
            <span className="mb-1.5 block text-[13px] text-ink-soft">Usuari</span>
            <input
              name="username" type="text" autoComplete="username" autoCapitalize="none" spellCheck={false}
              value={username} onChange={(e) => setUsername(e.target.value)} required
              className="w-full rounded-xl border border-line bg-surface px-3.5 py-2.5 text-[15px] outline-none transition focus:border-ink-mute focus:ring-2 focus:ring-ink/10"
            />
          </label>

          <label className="block">
            <span className="mb-1.5 block text-[13px] text-ink-soft">Contrasenya</span>
            <span className="relative block">
              <input
                name="password" type={show ? "text" : "password"} autoComplete="current-password"
                value={password} onChange={(e) => setPassword(e.target.value)} required
                className="w-full rounded-xl border border-line bg-surface py-2.5 pl-3.5 pr-11 text-[15px] outline-none transition focus:border-ink-mute focus:ring-2 focus:ring-ink/10"
              />
              <button
                type="button" onClick={() => setShow((v) => !v)}
                aria-label={show ? "Amaga la contrasenya" : "Mostra la contrasenya"} aria-pressed={show}
                className="absolute inset-y-0 right-1.5 my-auto grid size-8 place-items-center rounded-full text-ink-mute transition hover:text-ink"
              >
                {show ? <EyeOff className="size-[17px]" /> : <Eye className="size-[17px]" />}
              </button>
            </span>
          </label>

          <p role="alert" aria-live="polite" className="min-h-[20px] text-[13px] text-bad">{error}</p>

          <button
            type="submit" disabled={login.isPending || !username || !password}
            className="w-full rounded-full bg-ink px-5 py-2.5 text-[15px] font-medium text-paper transition hover:opacity-90 disabled:opacity-50"
          >
            {login.isPending ? "Entrant…" : "Entra"}
          </button>
        </form>
      </div>
    </main>
  );
}
