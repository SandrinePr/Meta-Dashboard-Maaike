import { api } from "./api.js";
import { runVerified } from "./verifiedAction.js";

const clean = (value) => String(value || "").trim().toLowerCase();

/** Create a client once. After a lost answer, use the client that is already stored. */
export async function createClientOnce(name) {
  const { result } = await runVerified(
    () => api("/api/clients", { method: "POST", body: { name } }),
    async () => {
      const payload = await api("/api/clients", { retry: false });
      return (payload?.clients || []).find((item) => clean(item.name) === clean(name)) || null;
    },
  );
  return result;
}
