import { NavLink } from "react-router-dom";
import { Cpu, BarChart3, Home, LogOut, Moon, SunMedium, Radio, WifiOff, Settings } from "./Icon";
import { useTheme } from "../lib/theme";
import { api, type Me } from "../lib/api";
import { useMutation, useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

export function Shell({ me, online, children }: { me: Me; online: boolean; children: ReactNode }) {
  const { theme, toggle } = useTheme();
  const demo = me.database === "demo";
  return (
    <div className="flex min-h-full flex-col">
      {demo && (
        <div className="bg-warn/15 px-4 py-1.5 text-center text-[12px] font-medium tracking-wide text-warn">
          Mode demostració · dades generades, no són lectures reals
        </div>
      )}
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-4 py-3 md:gap-x-6 md:px-8">
        <div className="flex items-baseline gap-3">
          <span className="text-[15px] font-semibold tracking-[-0.01em]">Mesural</span>
          <span className="hidden text-[13px] text-ink-mute sm:inline">Habitatge</span>
        </div>
        <nav className="order-3 -mx-1 flex w-full items-center gap-1 overflow-x-auto text-[13px] md:order-none md:ml-2 md:w-auto" aria-label="Navegació principal">
          <Tab to="/" icon={<Home className="size-[15px]" />} label="Plànol" />
          <Tab to="/analitica" icon={<BarChart3 className="size-[15px]" />} label="Anàlisi" />
          <Tab to="/dispositius" icon={<Cpu className="size-[15px]" />} label="Dispositius" />
          <Tab to="/configuracio" icon={<Settings className="size-[15px]" />} label="Configuració" />
        </nav>
        <div className="ml-auto flex shrink-0 items-center gap-1 md:gap-2">
          <SyncStatus online={online} />
          <button type="button" onClick={toggle} aria-label={theme === "dark" ? "Activa el mode clar" : "Activa el mode fosc"}
            className="grid size-8 place-items-center rounded-full text-ink-soft transition hover:bg-paper-2 hover:text-ink">
            {theme === "dark" ? <SunMedium className="size-[16px]" /> : <Moon className="size-[16px]" />}
          </button>
          <span className="hidden size-8 place-items-center rounded-full bg-paper-2 text-[12px] font-medium text-ink-soft md:grid" title="Sessió iniciada">
            M
          </span>
          <LogoutButton />
        </div>
      </header>
      <main className="flex min-h-0 flex-1 flex-col">{children}</main>
    </div>
  );
}

function Tab({ to, icon, label }: { to: string; icon: ReactNode; label: string }) {
  return (
    <NavLink to={to} end={to === "/"}
      className={({ isActive }) =>
        `flex items-center gap-2 rounded-full px-3 py-1.5 transition ${isActive ? "bg-paper-2 text-ink" : "text-ink-mute hover:text-ink"}`}>
      {icon}<span>{label}</span>
    </NavLink>
  );
}

function SyncStatus({ online }: { online: boolean }) {
  const { data } = useQuery({ queryKey: ["summary-sync"], queryFn: api.summary, refetchInterval: 30000 });
  const label = !online ? "Sense connexió" : data ? `${data.devices_online}/${data.devices_total} en línia` : "Sincronitzant";
  return (
    <div className="mr-1 hidden items-center gap-2 rounded-full px-2.5 py-1 text-[12px] text-ink-soft md:flex" aria-live="polite">
      {online ? <Radio className="size-[13px] text-good" /> : <WifiOff className="size-[13px] text-bad" />}
      <span className="num">{label}</span>
    </div>
  );
}

function LogoutButton() {
  const logout = useMutation({
    mutationFn: api.logout,
    onSuccess: () => { window.location.assign("/"); },
  });
  return (
    <button type="button" aria-label="Tanca la sessió" onClick={() => logout.mutate()} disabled={logout.isPending}
      className="grid size-8 place-items-center rounded-full text-ink-soft transition hover:bg-paper-2 hover:text-ink">
      <LogOut className="size-[15px]" />
    </button>
  );
}
