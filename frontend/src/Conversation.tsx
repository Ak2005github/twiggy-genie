import Markdown from "react-markdown";
import type { ChatEvent, Order, Preview, SavedTurn, Tool } from "./api";
import { Bill, ToolLine, Tracker, cartLines } from "./parts";

export type Item =
  | { kind: "text"; text: string; draft: boolean }
  | { kind: "tool"; tool: Tool }
  | { kind: "preview"; preview: Preview }
  | { kind: "placed"; order: Order }
  | { kind: "error"; message: string };

export interface Turn {
  text: string;
  items: Item[];
  state: "thinking" | "writing" | "waiting" | "done";
  waitSeconds?: number;
}

/** Fold one server event into the turn it belongs to. */
export function applyEvent(turn: Turn, event: ChatEvent): Turn {
  const last = turn.items[turn.items.length - 1];
  const draft = last?.kind === "text" && last.draft ? last : undefined;
  const add = (item: Item): Turn => ({ ...turn, state: "thinking", items: [...turn.items, item] });
  const replaceDraft = (text: string, isDraft: boolean): Turn => ({
    ...turn,
    state: "writing",
    items: [
      ...(draft ? turn.items.slice(0, -1) : turn.items),
      { kind: "text", text, draft: isDraft },
    ],
  });
  switch (event.kind) {
    case "delta":
      return replaceDraft((draft?.text ?? "") + event.data.text, true);
    case "reply": // the finished text, which wins over whatever was streamed
      return replaceDraft(event.data.text, false);
    case "tool_start": // text before a tool call is finished text
      return draft ? { ...replaceDraft(draft.text, false), state: "thinking" } : turn;
    case "tool":
      return add({ kind: "tool", tool: event.data });
    case "preview":
      return add({ kind: "preview", preview: event.data });
    case "placed":
      return add({ kind: "placed", order: event.data });
    case "wait":
      return { ...turn, state: "waiting", waitSeconds: event.data.seconds };
    case "error":
      return add({ kind: "error", message: event.data.message });
  }
}

export const fromSaved = (saved: SavedTurn): Turn => ({
  ...saved.events.reduce(applyEvent, { text: saved.text, items: [], state: "done" } as Turn),
  state: "done",
});

export function Conversation(props: {
  turns: Turn[];
  orders: Record<string, Order>;
  busy: boolean;
  onSay: (text: string) => void;
  onCancel: (id: string) => void;
}) {
  return (
    <div className="turns" role="log" aria-label="Conversation">
      {props.turns.map((turn, n) => (
        <article key={n}>
          <p className="user">{turn.text}</p>
          {turn.items.map((item, i) => {
            switch (item.kind) {
              case "text":
                return (
                  <div key={i} className="genie">
                    <Markdown>{item.text}</Markdown>
                  </div>
                );
              case "tool":
                return <ToolLine key={i} tool={item.tool} />;
              case "error":
                return (
                  <p key={i} className="error" role="alert">
                    {item.message}
                  </p>
                );
              case "placed":
                return (
                  <Tracker
                    key={i}
                    order={props.orders[item.order.order_id] ?? item.order}
                    onCancel={() => props.onCancel(item.order.order_id)}
                  />
                );
              case "preview":
                return (
                  <Bill
                    key={i}
                    title={item.preview.cart.restaurant_name!}
                    lines={cartLines(item.preview.cart)}
                    total={item.preview.cart.total}
                    foot={
                      <>
                        <p>
                          About {item.preview.cart.eta_minutes} minutes, to {item.preview.address}
                        </p>
                        {item.preview.reasons.map((r) => (
                          <p key={r} className="warn">
                            {r}
                          </p>
                        ))}
                      </>
                    }
                  >
                    {n === props.turns.length - 1 && turn.state === "done" && (
                      <div className="answer">
                        <button className="main" disabled={props.busy} onClick={() => props.onSay("yes")}>
                          {item.preview.second_ask ? "Yes, I’m sure" : "Yes, place the order"}
                        </button>
                        <button disabled={props.busy} onClick={() => props.onSay("no")}>
                          No
                        </button>
                      </div>
                    )}
                  </Bill>
                );
            }
          })}
          {turn.state === "thinking" && <p className="status">Genie is looking…</p>}
          {turn.state === "waiting" && (
            <p className="status">The AI provider is busy. Continuing in {turn.waitSeconds} seconds…</p>
          )}
        </article>
      ))}
    </div>
  );
}
