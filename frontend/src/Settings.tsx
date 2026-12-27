import { type FormEvent, useState } from "react";
import { type Profile, api } from "./api";
import { Dialog } from "./parts";
import { ProfileFields, readProfile } from "./ProfileForm";

export function Settings(props: {
  me: Profile;
  onSaved: (me: Profile) => void;
  onLogout: () => void;
  onClose: () => void;
}) {
  const [note, setNote] = useState("");
  const [token, setToken] = useState("");

  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try {
      props.onSaved(await api.saveProfile(readProfile(e.currentTarget)));
      setNote("Saved. Genie follows this from your next message.");
    } catch (err) {
      setNote((err as Error).message);
    }
  }

  const config = JSON.stringify(
    {
      mcpServers: {
        twiggy: {
          url: `${location.origin}/mcp`,
          headers: { Authorization: `Bearer ${token}` },
        },
      },
    },
    null,
    2,
  );

  return (
    <Dialog title="Your profile" onClose={props.onClose}>
      <form onSubmit={save}>
        <ProfileFields value={props.me} />
        <button className="main">Save profile</button>
        <p role="status">{note}</p>
      </form>
      <section>
        <h3>Order from another assistant</h3>
        <p>Cursor, Claude Desktop and other MCP apps can order for you with a personal token.</p>
        {token ? (
          <>
            <p>For Cursor, put this in mcp.json. The token is shown only once, so copy it now.</p>
            <pre>{config}</pre>
            <button onClick={() => navigator.clipboard.writeText(config)}>Copy settings</button>
          </>
        ) : (
          <button onClick={() => api.token().then((t) => setToken(t.token))}>Create a token</button>
        )}
      </section>
      <button className="quiet" onClick={props.onLogout}>
        Log out
      </button>
    </Dialog>
  );
}
