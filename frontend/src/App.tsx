import { Route, Routes } from "react-router-dom";
import { Provisioning } from "./pages/Provisioning";
import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "./lib/api";
import { Shell } from "./components/Shell";
import { Home } from "./pages/Home";
import { Analytics } from "./pages/Analytics";
import { Devices } from "./pages/Devices";
import { PlanSettings } from "./pages/PlanSettings";
import { Login } from "./pages/Login";

export function App() {
  const me = useQuery({ queryKey: ["me"], queryFn: api.me, retry: false });

  if (me.isPending) return <Splash />;
  if (me.isError || !me.data?.authenticated) {
    return <Login />;
  }
  return (
    <Shell me={me.data} online>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/configuracio" element={<PlanSettings />} />
        <Route path="/analitica" element={<Analytics />} />
        <Route path="/dispositius" element={<Devices />} />
        <Route path="/dispositius/nou" element={<Provisioning />} />
        <Route path="*" element={<p className="p-8 text-ink-soft">Pàgina no trobada.</p>} />
      </Routes>
    </Shell>
  );
}

function Splash() {
  return <div className="grid h-full place-items-center text-[13px] text-ink-mute">Mesural</div>;
}

export { ApiError };
