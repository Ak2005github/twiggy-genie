import { useCallback, useEffect, useRef, useState } from "react";
import {
  type Cart,
  type ChatEvent,
  type Order,
  type Profile,
  type Suggestions,
  api,
  rupees,
} from "./api";
import { type Turn, Conversation, applyEvent, fromSaved } from "./Conversation";
import { Bill, FoodMark, cartLines } from "./parts";
import { Settings } from "./Settings";
import { type VoiceLang, speak, useVoice } from "./voice";

const EXAMPLES = [
  "Order something spicy under ₹300 that arrives in 30 minutes",
  "Kuch halka khana hai, under 200",
  "Surprise me with a dessert",
];

export function Home({ me, setMe }: { me: Profile; setMe: (me: Profile | null) => void }) {
  const [cart, setCart] = useState<Cart>();
  const [orders, setOrders] = useState<Record<string, Order>>({});
  const [turns, setTurns] = useState<Turn[]>([]);
  const [ideas, setIdeas] = useState<Suggestions>();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [settings, setSettings] = useState(false);
  const [billOpen, setBillOpen] = useState(false);
  const [aloud, setAloud] = useState(false);
  const [note, setNote] = useState("");
  const [groupLink, setGroupLink] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const busyRef = useRef(false);

  const loadAll = useCallback(() => {
    api.cart().then(setCart);
    api.orders().then((all) => setOrders(Object.fromEntries(all.map((o) => [o.order_id, o]))));
  }, []);

  // Live updates. They also arrive when another client, such as Cursor or a friend with the
  // group link, changes the same cart.
  useEffect(() => {
    const live = new EventSource("/api/events");
    live.addEventListener("ready", loadAll); // also after a reconnect, to catch up
    live.addEventListener("cart", (e) => setCart(JSON.parse(e.data)));
    live.addEventListener("order", (e) => {
      const order: Order = JSON.parse(e.data);
      setOrders((all) => ({ ...all, [order.order_id]: order }));
    });
    return () => live.close();
  }, [loadAll]);

  useEffect(() => {
    api.transcript().then((t) => setTurns(t.turns.map(fromSaved)));
  }, []);
  useEffect(() => {
    api.suggestions().then(setIdeas);
  }, [me]);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [turns]);

  const send = useCallback(
    async (message: string) => {
      const said = message.trim();
      if (!said || busyRef.current) return;
      busyRef.current = true;
      setBusy(true);
      setText("");
      setNote("");
      setTurns((all) => [...all, { text: said, items: [], state: "thinking" }]);
      let listed = ""; // dishes are on screen, not in the reply, so read them out too
      const update = (event: ChatEvent) => {
        setTurns((all) => [...all.slice(0, -1), applyEvent(all[all.length - 1], event)]);
        if (event.kind === "dishes") {
          listed = event.data.dishes.map((d) => `${d.number}: ${d.name}, ₹${d.price}. `).join("");
        }
        if (event.kind === "reply" && aloud) speak(listed + event.data.text);
      };
      try {
        await api.chat(said, update);
      } catch (e) {
        update({ kind: "error", data: { message: (e as Error).message } });
      }
      setTurns((all) => [...all.slice(0, -1), { ...all[all.length - 1], state: "done" }]);
      busyRef.current = false;
      setBusy(false);
    },
    [aloud],
  );

  const voice = useVoice(setText, send);

  async function newChat() {
    await api.newChat();
    setTurns([]);
    api.suggestions().then(setIdeas);
  }

  async function invite() {
    try {
      const group = await api.startGroup();
      const link = `${location.origin}/g/${group.code}`;
      setGroupLink(link);
      await navigator.clipboard.writeText(link).then(
        () => setNote("Link copied. Friends can add dishes to this bill without an account."),
        () => setNote("Share this link with your friends."),
      );
    } catch (e) {
      setNote((e as Error).message);
    }
  }

  async function cancel(id: string) {
    try {
      const order = await api.cancel(id);
      setOrders((all) => ({ ...all, [id]: order }));
    } catch (e) {
      setNote((e as Error).message);
      loadAll();
    }
  }

  const count = cart?.items.reduce((n, i) => n + i.quantity, 0) ?? 0;

  return (
    <div className="home">
      <header className="bar">
        <p className="wordmark">Twiggy</p>
        <nav>
          <button onClick={newChat} disabled={busy}>
            New chat
          </button>
          <button onClick={() => setSettings(true)}>{me.name || "Profile"}</button>
        </nav>
      </header>

      <main className="chat">
        <div className="scroll">
          {turns.length === 0 && ideas && (
            <section className="start">
              <h1>{me.name ? `${me.name}, ready for` : "Ready for"} {article(ideas.slot)}?</h1>
              <ul className="ideas">
                {ideas.dishes.map((d) => (
                  <li key={d.id}>
                    <button onClick={() => send(`Order ${d.name} from ${d.restaurant_name}`)}>
                      <FoodMark type={d.veg_type} />
                      <span>
                        {d.name}
                        <small>
                          {d.restaurant_name}, {d.eta_minutes} minutes
                        </small>
                      </span>
                      <span>{rupees(d.price)}</span>
                    </button>
                  </li>
                ))}
              </ul>
              <p>Or say what you feel like:</p>
              <ul className="examples">
                {ideas.usual[0] && (
                  <li>
                    <button className="link" onClick={() => send("Order my usual")}>
                      Order my usual, {ideas.usual[0].dish} from {ideas.usual[0].restaurant}
                    </button>
                  </li>
                )}
                {EXAMPLES.map((e) => (
                  <li key={e}>
                    <button className="link" onClick={() => send(e)}>
                      {e}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
          <Conversation turns={turns} orders={orders} busy={busy} onSay={send} onCancel={cancel} />
          <div ref={end} />
        </div>

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send(text);
          }}
        >
          {(note || voice.problem) && <p role="status">{voice.problem || note}</p>}
          <div>
            <input
              aria-label="Message to Genie"
              placeholder={voice.listening ? "Listening…" : "What would you like to eat?"}
              value={text}
              onChange={(e) => setText(e.target.value)}
              maxLength={1000}
            />
            {voice.supported && (
              <button
                type="button"
                className={voice.listening ? "mic on" : "mic"}
                aria-pressed={voice.listening}
                aria-label={voice.listening ? "Stop listening" : "Speak your order"}
                onClick={voice.listen}
                disabled={busy}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <rect x="9" y="3" width="6" height="11" rx="3" />
                  <path d="M6 11a6 6 0 0 0 12 0M12 17v4" fill="none" strokeWidth="2" />
                </svg>
              </button>
            )}
            <button className="main" disabled={busy || !text.trim()}>
              Send
            </button>
          </div>
          <div className="voice-options">
            <label className="check">
              <input
                type="checkbox"
                checked={aloud}
                onChange={(e) => {
                  setAloud(e.target.checked);
                  if (!e.target.checked) speechSynthesis.cancel();
                }}
              />
              Read replies aloud
            </label>
            {voice.supported && (
              <label>
                Speak in{" "}
                <select
                  value={voice.lang}
                  onChange={(e) => voice.setLang(e.target.value as VoiceLang)}
                >
                  <option value="en-IN">English</option>
                  <option value="hi-IN">हिन्दी</option>
                </select>
              </label>
            )}
          </div>
        </form>
      </main>

      <button
        className="bill-toggle"
        aria-expanded={billOpen}
        onClick={() => setBillOpen(!billOpen)}
      >
        {billOpen ? "Hide bill" : `Bill: ${count} ${count === 1 ? "item" : "items"}, ${rupees(cart?.total ?? 0)}`}
      </button>
      <aside className={billOpen ? "side open" : "side"} aria-label="Your bill">
        {cart && cart.items.length > 0 ? (
          <Bill
            title={cart.restaurant_name!}
            lines={cartLines(cart)}
            total={cart.total}
            onQuantity={(id, quantity) =>
              api.setQuantity(id, quantity).then(setCart, (e) => setNote(e.message))
            }
            foot={
              <>
                <p>About {cart.eta_minutes} minutes</p>
                {cart.warnings.map((w) => (
                  <p key={w} className="warn">
                    {w}
                  </p>
                ))}
              </>
            }
          >
            <button className="main" disabled={busy} onClick={() => send("Order what is on my bill")}>
              Review and order
            </button>
            <div className="bill-actions">
              <button className="quiet" onClick={invite}>
                Invite friends
              </button>
              <button className="quiet" onClick={() => api.clearCart().then(setCart)}>
                Empty bill
              </button>
            </div>
            {groupLink && (
              <input readOnly value={groupLink} aria-label="Group order link" onFocus={(e) => e.target.select()} />
            )}
          </Bill>
        ) : (
          <div className="bill blank">
            <h2>Your bill</h2>
            <p>Dishes you ask for are written here.</p>
          </div>
        )}
      </aside>

      {settings && (
        <Settings
          me={me}
          onSaved={(saved) => {
            setMe(saved);
            loadAll();
          }}
          onLogout={() => api.logout().then(() => setMe(null))}
          onClose={() => setSettings(false)}
        />
      )}
    </div>
  );
}

const article = (slot: string) => (/^(evening snack|late-night bite)$/.test(slot) ? `a${/^e/.test(slot) ? "n" : ""} ${slot}` : slot);
