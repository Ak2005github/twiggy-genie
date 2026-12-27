import "@fontsource-variable/anek-latin/wdth.css";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { type Profile, api } from "./api";
import { GroupPage } from "./GroupPage";
import { Home } from "./Home";
import "./styles.css";
import { Welcome } from "./Welcome";

function App() {
  const [me, setMe] = useState<Profile | null>();
  useEffect(() => {
    api.me().then(setMe, () => setMe(null));
  }, []);
  if (me === undefined) return null;
  if (me === null) return <Welcome onIn={setMe} />;
  return <Home me={me} setMe={setMe} />;
}

const group = /^\/g\/([\w-]+)$/.exec(location.pathname)?.[1];

createRoot(document.getElementById("root")!).render(
  <StrictMode>{group ? <GroupPage code={group} /> : <App />}</StrictMode>,
);
