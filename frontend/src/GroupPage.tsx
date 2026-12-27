import { useEffect, useState } from "react";
import { type Group, api, rupees } from "./api";
import { FoodMark } from "./parts";

/** What a friend sees after opening a shared link. No account needed. */
export function GroupPage({ code }: { code: string }) {
  const [group, setGroup] = useState<Group>();
  const [name, setName] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    const load = () => api.group(code).then(setGroup, (e) => setNote(e.message));
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [code]);

  async function add(id: string, dish: string) {
    if (!name.trim()) return setNote("Enter your name first, so your friend knows whose dish it is.");
    try {
      setGroup(await api.addToGroup(code, { friend: name, dish_id: id }));
      setNote(`${dish} is on the bill.`);
    } catch (e) {
      setNote((e as Error).message);
    }
  }

  if (!group) return <main className="group">{note ? <p>{note}</p> : <p>Opening the menu…</p>}</main>;
  return (
    <main className="group">
      <p className="wordmark">Twiggy</p>
      <h1>
        {group.host} is ordering from {group.restaurant_name}
      </h1>
      {group.is_open ? (
        <label>
          Your name
          <input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} />
        </label>
      ) : (
        <p>This order is closed. Ask {group.host} for a new link.</p>
      )}
      <p className="note" role="status">
        {note}
      </p>
      {group.items.length > 0 && (
        <section>
          <h2>Added so far</h2>
          <ul>
            {group.items.map((i, n) => (
              <li key={n}>
                {i.friend}: {i.quantity} × {i.dish_name}
              </li>
            ))}
          </ul>
        </section>
      )}
      {group.is_open && (
        <section>
          <h2>Menu</h2>
          <ul className="menu">
            {group.dishes.map((d) => (
              <li key={d.id}>
                <FoodMark type={d.veg_type} />
                <span>
                  {d.name}
                  <small>
                    Spice {d.spice_level} of 5
                    {d.allergens.length > 0 &&
                      `, contains ${d.allergens.join(", ").replaceAll("_", " ")}`}
                  </small>
                </span>
                <span>{rupees(d.price)}</span>
                <button onClick={() => add(d.id, d.name)} aria-label={`Add ${d.name}`}>
                  Add
                </button>
              </li>
            ))}
          </ul>
          {group.hidden > 0 && (
            <p>{group.hidden} dishes are left out because of {group.host}’s food rules.</p>
          )}
        </section>
      )}
    </main>
  );
}
