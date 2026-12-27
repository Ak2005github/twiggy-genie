export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface Profile {
  id: string;
  email: string | null;
  name: string;
  diet: Diet;
  allergens: string[];
  default_budget: number | null;
  address: string;
  city: string;
}

export interface CartLine {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  spice_level: number;
}

export interface Cart {
  restaurant_name: string | null;
  items: CartLine[];
  total: number;
  eta_minutes: number | null;
  warnings: string[];
}

export type Status =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "CANCELLED";

export interface Order {
  order_id: string;
  status: Status;
  restaurant_name: string;
  items: { dish_id: string; name: string; quantity: number; unit_price: number }[];
  total: number;
  delivery_address: string;
  eta_minutes: number;
  can_cancel: boolean;
  history: { status: Status; at: string }[];
}

export interface Preview {
  cart: Cart;
  address: string;
  reasons: string[];
  second_ask: boolean;
}

export interface Tool {
  name: string;
  arguments: Record<string, unknown>;
  ok: boolean;
  output: string;
  seconds: number;
}

export interface Dish {
  number: number;
  id: string;
  name: string;
  price: number;
  veg_type: string;
  spice_level?: number;
  eta_minutes: number;
  restaurant: string;
}

export interface Suggestions {
  slot: string;
  dishes: {
    id: string;
    name: string;
    price: number;
    veg_type: string;
    eta_minutes: number;
    restaurant_name: string;
  }[];
  usual: { dish_id: string; dish: string; restaurant: string; times: number }[];
}

export interface Group {
  code: string;
  host: string;
  restaurant_name: string;
  is_open: boolean;
  dishes: {
    id: string;
    name: string;
    price: number;
    veg_type: string;
    spice_level: number;
    allergens: string[];
  }[];
  hidden: number;
  items: { friend: string; dish_name: string; quantity: number }[];
}

export type ChatEvent =
  | { kind: "tool_start"; data: { name: string } }
  | { kind: "tool"; data: Tool }
  | { kind: "delta"; data: { text: string } }
  | { kind: "retract"; data: object }
  | { kind: "dishes"; data: { dishes: Dish[] } }
  | { kind: "preview"; data: Preview }
  | { kind: "placed"; data: Order }
  | { kind: "reply"; data: { text: string } }
  | { kind: "wait"; data: { seconds: number } }
  | { kind: "error"; data: { message: string } };

export interface SavedTurn {
  text: string;
  events: ChatEvent[];
}

export class ApiError extends Error {
  constructor(
    public code: string,
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request(path: string, method: string, body?: unknown): Promise<Response> {
  const res = await fetch(`/api${path}`, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.ok) return res;
  const error = await res.json().then(
    (j) => j.error,
    () => null,
  );
  const fields = error?.details?.fields as { field: string; problem: string }[] | undefined;
  const message = fields?.length
    ? fields.map((f) => `${f.field.replace("_", " ")}: ${f.problem}`).join(". ")
    : (error?.message ?? "Twiggy did not answer. Check your connection and try again.");
  throw new ApiError(error?.code ?? "UNKNOWN", message, res.status);
}

async function json<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await request(path, method, body);
  return res.status === 204 ? (undefined as T) : res.json();
}

export const api = {
  me: () => json<Profile>("/me"),
  signup: (body: object) => json<Profile>("/auth/signup", "POST", body),
  login: (body: object) => json<Profile>("/auth/login", "POST", body),
  demo: () => json<Profile>("/auth/demo", "POST"),
  logout: () => json<void>("/auth/logout", "POST"),
  saveProfile: (body: object) => json<Profile>("/me", "PATCH", body),
  token: () => json<{ token: string }>("/tokens", "POST"),
  cart: () => json<Cart>("/cart"),
  setQuantity: (id: string, quantity: number) =>
    json<Cart>(`/cart/items/${id}`, "PATCH", { quantity }),
  clearCart: () => json<Cart>("/cart", "DELETE"),
  orders: () => json<Order[]>("/orders"),
  cancel: (id: string) => json<Order>(`/orders/${id}/cancel`, "POST"),
  suggestions: () => json<Suggestions>("/suggestions"),
  transcript: () => json<{ turns: SavedTurn[] }>("/genie/chat"),
  newChat: () => json<void>("/genie/chat", "DELETE"),
  startGroup: () => json<Group>("/groups", "POST"),
  group: (code: string) => json<Group>(`/groups/${encodeURIComponent(code)}`),
  addToGroup: (code: string, body: object) =>
    json<Group>(`/groups/${encodeURIComponent(code)}/items`, "POST", body),

  /** Send one message and hand over each event as it arrives. */
  async chat(message: string, onEvent: (event: ChatEvent) => void): Promise<void> {
    const res = await request("/genie/chat", "POST", { message });
    const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      buffer += value;
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop()!;
      for (const block of blocks) {
        const kind = /^event: (.+)$/m.exec(block)?.[1];
        const data = /^data: (.+)$/m.exec(block)?.[1];
        if (kind && data) onEvent({ kind, data: JSON.parse(data) } as ChatEvent);
      }
    }
  },
};

export const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
