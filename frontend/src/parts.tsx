import type { ReactNode } from "react";
import { useEffect, useRef } from "react";
import { type Cart, type Order, type Status, type Tool, rupees } from "./api";

/** The mark printed on every packet of food in India. */
export function FoodMark({ type }: { type: string }) {
  const label = type === "veg" ? "Vegetarian" : type === "egg" ? "Contains egg" : "Non-vegetarian";
  return (
    <svg className={`mark mark-${type}`} viewBox="0 0 16 16" role="img" aria-label={label}>
      <rect x="1" y="1" width="14" height="14" rx="1.5" fill="none" strokeWidth="1.8" />
      {type === "nonveg" ? <path d="M8 4l4.2 7.6H3.8z" /> : <circle cx="8" cy="8" r="3.6" />}
    </svg>
  );
}

/** The bill. The same slip is the live cart, the preview and the receipt. */
export function Bill(props: {
  title: string;
  lines: { key: string; name: string; quantity: number; amount: number }[];
  total: number;
  foot?: ReactNode;
  stamp?: string;
  onQuantity?: (key: string, quantity: number) => void;
  children?: ReactNode;
}) {
  return (
    <section className="bill" aria-label={props.title}>
      <h2>{props.title}</h2>
      <table>
        <thead>
          <tr>
            <th scope="col">Qty</th>
            <th scope="col">Item</th>
            <th scope="col">Amount</th>
          </tr>
        </thead>
        <tbody>
          {props.lines.map((l) => (
            <tr key={l.key}>
              <td>
                {props.onQuantity ? (
                  <span className="stepper">
                    <button
                      aria-label={`One less ${l.name}`}
                      onClick={() => props.onQuantity!(l.key, l.quantity - 1)}
                    >
                      −
                    </button>
                    <span>{l.quantity}</span>
                    <button
                      aria-label={`One more ${l.name}`}
                      onClick={() => props.onQuantity!(l.key, l.quantity + 1)}
                    >
                      +
                    </button>
                  </span>
                ) : (
                  l.quantity
                )}
              </td>
              <td>{l.name}</td>
              <td>{rupees(l.amount)}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={2}>Total</td>
            <td>{rupees(props.total)}</td>
          </tr>
        </tfoot>
      </table>
      {props.foot && <div className="bill-foot">{props.foot}</div>}
      {props.children}
      {props.stamp && <span className="stamp">{props.stamp}</span>}
    </section>
  );
}

export const cartLines = (cart: Cart) =>
  cart.items.map((i) => ({
    key: i.dish_id,
    name: i.name,
    quantity: i.quantity,
    amount: i.line_total,
  }));

const STEPS: [Status, string][] = [
  ["PLACED", "Order placed"],
  ["ACCEPTED", "Restaurant accepted"],
  ["PREPARING", "Cooking"],
  ["OUT_FOR_DELIVERY", "On the way"],
  ["DELIVERED", "Delivered"],
];

export function Tracker({ order, onCancel }: { order: Order; onCancel: () => void }) {
  const reached = STEPS.findIndex(([s]) => s === order.status);
  const cancelled = order.status === "CANCELLED";
  const time = (s: Status) => {
    const at = order.history.find((h) => h.status === s)?.at;
    return at && new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  };
  return (
    <div className="tracker">
      <Bill
        title={order.restaurant_name}
        lines={order.items.map((i) => ({
          key: i.dish_id,
          name: i.name,
          quantity: i.quantity,
          amount: i.unit_price * i.quantity,
        }))}
        total={order.total}
        foot={<p>To {order.delivery_address}</p>}
        stamp={cancelled ? "Cancelled" : "Placed"}
      />
      {cancelled ? (
        <p>This order was cancelled.</p>
      ) : (
        <ol aria-label="Order progress" aria-live="polite">
          {STEPS.map(([status, label], i) => (
            <li
              key={status}
              className={i < reached ? "done" : i === reached ? "now" : ""}
              aria-current={i === reached ? "step" : undefined}
            >
              {label} <time>{time(status)}</time>
            </li>
          ))}
        </ol>
      )}
      {order.can_cancel && (
        <button className="quiet" onClick={onCancel}>
          Cancel order
        </button>
      )}
    </div>
  );
}

/** One tool call as a sentence. The exact arguments are one click away. */
export function ToolLine({ tool }: { tool: Tool }) {
  const a = tool.arguments as Record<string, any>;
  const search = [
    a.query && `“${a.query}”`,
    a.cuisine,
    a.course,
    a.veg_only && "vegetarian",
    a.max_price && `up to ${rupees(a.max_price)}`,
    a.min_spice && `spice ${a.min_spice} or more`,
    a.max_spice !== undefined && `spice ${a.max_spice} or less`,
    a.max_eta_minutes && `within ${a.max_eta_minutes} minutes`,
    a.min_rating && `rated ${a.min_rating} or more`,
    a.exclude_allergens?.length && `no ${a.exclude_allergens.join(", ")}`,
  ].filter(Boolean);
  const said: Record<string, string> = {
    search_restaurants: `Searched ${search.join(", ") || "all dishes"}`,
    get_menu: "Read the menu",
    add_to_cart: `Added ${a.quantity ?? 1} to the bill`,
    update_cart_item: a.quantity === 0 ? "Removed a dish" : `Changed the quantity to ${a.quantity}`,
    view_cart: "Checked the bill",
    preview_order: "Prepared the order preview",
    place_order: "Sent the confirmed order",
    track_order: "Checked the order",
    cancel_order: "Cancelled the order",
  };
  if (tool.output.includes("NOT_CHOSEN")) said[tool.name] = "Waited for you to choose a dish";
  if (tool.output.includes("TOO_VAGUE")) said[tool.name] = "Needs to know what you feel like";
  const shown = tool.ok || /NOT_CHOSEN|TOO_VAGUE/.test(tool.output);
  return (
    <details className={shown ? "tool" : "tool refused"}>
      <summary>
        {shown ? (said[tool.name] ?? tool.name) : `Refused: ${tool.name.replaceAll("_", " ")}`}
      </summary>
      <code>
        {tool.name}({JSON.stringify(tool.arguments)}) took {tool.seconds.toFixed(2)} s
      </code>
      {tool.output && <p>{tool.output.replace(/^ERROR (Error executing tool \w+: )?/, "")}</p>}
    </details>
  );
}

export function Dialog(props: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => ref.current?.showModal(), []);
  return (
    <dialog ref={ref} onClose={props.onClose} aria-label={props.title}>
      <header>
        <h2>{props.title}</h2>
        <button className="quiet" onClick={() => ref.current?.close()}>
          Close
        </button>
      </header>
      {props.children}
    </dialog>
  );
}
