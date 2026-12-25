export type Device = {
  id: string; name: string; device_type: "ESP32" | "ESP8266" | "Apple Home"; sensor_type: string;
  measurement_type: "ambient_interior" | "ambient_exterior" | "surface" | "other";
  room_id: string | null; position_x: number | null; position_y: number | null; position_height_m: number | null;
  physical_x_m: number | null; physical_y_m: number | null; room_manual: boolean;
  location_description: string | null; placement_since: string | null;
  color: string; installation_notes: string | null; firmware_version: string | null;
  profile_id?: string; target_firmware_version?: string | null; update_state?: "requested" | "downloading" | "installing" | "completed" | "failed" | null;
  update_detail?: string | null; update_state_at?: string | null; migration_required?: boolean; rotation_requested?: boolean; pending_credentials?: number;
  expected_interval_seconds: number; temperature_offset: number; humidity_offset: number;
  has_humidity: boolean; last_seen_at: string | null; enabled: boolean; active_credentials: number;
  is_exterior: boolean;
};

export type Room = {
  id: string; name: string; polygon: [number, number][] | null;
  area_m2: number | null; area_source: "manual" | "calculated" | null; calculated_area_m2: number | null;
  ceiling_height_m: number | null; volume_m3: number | null;
};

export type PlanInfo = {
  image: string | null; image_width: number | null; image_height: number | null; calibrated: boolean; plan_width_m: number | null; plan_height_m: number | null; note: string;
};

export type Placement = {
  id: number; room_id: string | null; position_x: number | null; position_y: number | null;
  physical_x_m: number | null; physical_y_m: number | null; height_m: number | null; is_exterior: boolean;
  room_manual: boolean; location_description: string | null; valid_from: string; valid_to: string | null;
};

export type Condition = {
  device_id: string; name: string; room_id: string | null; status: "online" | "stale" | "never_seen" | "disabled";
  temperature_c: number | null; humidity_pct: number | null; dew_point_c?: number | null;
  measured_at: string | null; age_seconds?: number; is_current?: boolean; is_exterior: boolean;
  measurement_type: string;
};

export type Snapshot = {
  at: string;
  devices: Array<{ device_id: string; name: string; room_id: string | null; is_exterior: boolean;
    position_x: number | null; position_y: number | null; height_m: number | null;
    measurement_type: string; temperature_c: number | null; humidity_pct: number | null;
    measured_at: string | null; age_seconds: number | null; is_real_reading: boolean }>;
};

export type HistorySeries = {
  device_id: string; unit: string; bucket_minutes: number; from: string; to: string; coverage_pct: number;
  samples: number; points: Array<{ at: string; min: number; max: number; avg: number; samples: number }>;
  error?: string;
};

export type DailyExtreme = { day: string; min_c: number; min_at: string; max_c: number; max_at: string; samples: number };
export type AnalyticsDevice = {
  device_id: string; name?: string; error?: string; samples: number;
  minutes_below_temp: number; minutes_above_humidity: number; minutes_missing_data: number;
  largest_loss_in_window: { window_minutes: number; loss_c: number; starts_at: string } | null;
  daily: DailyExtreme[];
};
export type AnalyticsSummary = { from: string; to: string; note: string; devices: AnalyticsDevice[] };

export type HardwareProfile = {
  id: string; name: string; mcu: string; sensor: string; has_humidity: boolean;
  min_interval_seconds: number; default_gpio: number; firmware_built: boolean;
};
export type FirmwareRelease = {
  profile_id: string; version: string; sha256: string; size_bytes: number; changelog: string;
  published_at: string; withdrawn: boolean; factory_available: boolean;
};

export type Me = { authenticated: boolean; database?: "production" | "demo" | null };

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

const CSRF_HEADER = { "X-Requested-With": "mesural" };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "same-origin",
    ...init,
    headers: { Accept: "application/json", ...(init?.body ? { "Content-Type": "application/json" } : {}), ...CSRF_HEADER, ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail ?? detail; } catch { /* keep statusText */ }
    throw new ApiError(res.status, typeof detail === "string" ? detail : "error");
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  me: () => request<Me>("/api/me"),
  rooms: () => request<Room[]>("/api/rooms"),
  devices: () => request<Device[]>("/api/devices"),
  conditions: () => request<{ generated_at: string; devices: Condition[] }>("/api/conditions"),
  summary: () => request<{
    interior_mean_c: number | null; interior_mean_humidity_pct: number | null; exterior_c: number | null;
    coldest_device: { device_id: string; name: string; temperature_c: number } | null;
    devices_online: number; devices_total: number; generated_at: string;
  }>("/api/summary"),
  snapshot: (at: Date) => request<Snapshot>(`/api/snapshot?at=${encodeURIComponent(at.toISOString())}`),
  history: (ids: string[], start: Date, end: Date, bucket: number) =>
    request<{ series: HistorySeries[] }>(`/api/history?device_ids=${ids.join(",")}&start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}&bucket_minutes=${bucket}`),
  analyticsSummary: (ids: string[], start: Date, end: Date, tempLow: number, humHigh: number, lossWindow: number) =>
    request<AnalyticsSummary>(`/api/analytics/summary?device_ids=${ids.join(",")}&start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}&temp_low=${tempLow}&hum_high=${humHigh}&loss_window_min=${lossWindow}`),
  cooling: (id: string, start: Date, end: Date) =>
    request<Record<string, number | boolean | null>>(`/api/analytics/cooling?device_id=${id}&start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}`),
  createDevice: (body: Partial<Device> & { id: string; name: string }) =>
    request<{ device: Device; device_key: string }>("/api/devices", { method: "POST", body: JSON.stringify(body) }),
  updateDevice: (id: string, body: Partial<Device>) =>
    request<Device>(`/api/devices/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  plan: () => request<PlanInfo>("/api/plan"),
  uploadPlan: (file: File, preserveLayout: boolean) =>
    request<PlanInfo>(`/api/plan/image?preserve_layout=${preserveLayout}`, {
      method: "PUT", body: file, headers: { "Content-Type": file.type || "application/octet-stream" },
    }),
  createRoom: (body: { name: string; polygon: [number, number][]; ceiling_height_m?: number | null; area_m2?: number | null }) =>
    request<Room>("/api/rooms", { method: "POST", body: JSON.stringify(body) }),
  setPlanScale: (body: { plan_width_m: number } | { p1: number[]; p2: number[]; known_distance_m: number }) =>
    request<PlanInfo>("/api/plan/scale", { method: "PUT", body: JSON.stringify(body) }),
  updateRoom: (id: string, body: Partial<Pick<Room, "name" | "polygon" | "ceiling_height_m">> & { area_m2?: number | null }) =>
    request<Room>(`/api/rooms/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  placements: (id: string) => request<Placement[]>(`/api/devices/${id}/placements`),
  placeDevice: (id: string, body: { position_x?: number | null; position_y?: number | null; position_height_m?: number | null;
    is_exterior?: boolean; room_id?: string | null; location_description?: string | null; valid_from?: string }) =>
    request<Device>(`/api/devices/${id}/placement`, { method: "POST", body: JSON.stringify(body) }),
  deleteDevice: (id: string) => request<void>(`/api/devices/${id}`, { method: "DELETE" }),
  replaceAppleHomeKey: (id: string) => request<{ device_key: string }>(`/api/devices/${id}/apple-home-key`, { method: "POST" }),
  requestKeyRotation: (id: string) => request<{ status: string }>(`/api/devices/${id}/credentials`, { method: "POST" }),
  profiles: () => request<HardwareProfile[]>("/api/provisioning/profiles"),
  firmware: () => request<FirmwareRelease[]>("/api/firmware"),
  claimDevice: (body: { pairing_id: string; device_id: string; name?: string; color?: string; interval_seconds?: number }) =>
    request<{ device: Device }>("/api/provisioning/claim", { method: "POST", body: JSON.stringify(body) }),
  requestUpdate: (id: string, version: string) =>
    request<Device>(`/api/devices/${id}/update`, { method: "POST", body: JSON.stringify({ version, confirm: true }) }),
  cancelUpdate: (id: string) => request<void>(`/api/devices/${id}/update/cancel`, { method: "POST" }),
  revokeKey: (id: string) => request<void>(`/api/devices/${id}/revoke`, { method: "POST" }),
  login: (username: string, password: string) =>
    request<void>("/api/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  logout: () => request<void>("/api/logout", { method: "POST" }),
};

export const exportUrl = (ids: string[], start: Date, end: Date) =>
  `/api/export.csv?device_ids=${ids.join(",")}&start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}`;
