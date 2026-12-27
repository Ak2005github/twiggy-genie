import type { Profile } from "./api";

export const CITIES = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const DIETS = [
  ["veg", "Vegetarian"],
  ["jain", "Jain"],
  ["eggetarian", "Vegetarian with egg"],
  ["nonveg", "Everything"],
];
const ALLERGENS = [
  ["dairy", "Dairy"],
  ["egg", "Egg"],
  ["fish", "Fish"],
  ["gluten", "Gluten"],
  ["peanut", "Peanut"],
  ["shellfish", "Shellfish"],
  ["soy", "Soy"],
  ["tree_nut", "Tree nuts"],
];

/** The food and delivery fields, shared by sign up and the profile. */
export function ProfileFields({ value }: { value?: Profile }) {
  return (
    <>
      <label>
        Name
        <input name="name" defaultValue={value?.name} autoComplete="name" maxLength={80} />
      </label>
      <label>
        Food you eat
        <select name="diet" defaultValue={value?.diet ?? "veg"}>
          {DIETS.map(([v, label]) => (
            <option key={v} value={v}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <fieldset>
        <legend>Allergies. Genie can never add a dish that contains these.</legend>
        {ALLERGENS.map(([v, label]) => (
          <label key={v} className="check">
            <input
              type="checkbox"
              name="allergens"
              value={v}
              defaultChecked={value?.allergens.includes(v)}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <div className="pair">
        <label>
          City
          <select name="city" defaultValue={value?.city ?? "Bengaluru"}>
            {CITIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label>
          Usual budget per order, ₹
          <input
            name="default_budget"
            type="number"
            min={1}
            max={100000}
            defaultValue={value?.default_budget ?? ""}
          />
        </label>
      </div>
      <label>
        Delivery address
        <input
          name="address"
          required
          minLength={3}
          maxLength={300}
          defaultValue={value?.address}
          autoComplete="street-address"
        />
      </label>
    </>
  );
}

export function readProfile(form: HTMLFormElement) {
  const data = new FormData(form);
  return {
    ...Object.fromEntries([...data].filter(([k]) => k !== "allergens")),
    allergens: data.getAll("allergens"),
    default_budget: Number(data.get("default_budget")) || null,
  };
}
