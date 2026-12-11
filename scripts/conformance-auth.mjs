// Both pinned conformance clients use fetch and undici.request but have no
// header flag. Configure their dispatcher only for the local test endpoint.
import { realpathSync } from "node:fs";
import { createRequire } from "node:module";

const entry = process.argv[1] && realpathSync(process.argv[1]);
if (entry?.endsWith("/@modelcontextprotocol/conformance/dist/index.js")) {
  const token = process.env.APPLE_MCP_CONFORMANCE_TOKEN;
  if (!token) throw new Error("Missing conformance test token");

  const { getGlobalDispatcher, setGlobalDispatcher } = createRequire(entry)("undici");
  const client = getGlobalDispatcher().compose(dispatch => (options, handler) => {
    if (String(options.origin) !== "http://127.0.0.1:8765" || options.path !== "/mcp") {
      return dispatch(options, handler);
    }
    const value = "Bearer " + token;
    const headers = Array.isArray(options.headers)
      ? [...options.headers, "authorization", value]
      : { ...options.headers, authorization: value };
    return dispatch({ ...options, headers }, handler);
  });
  setGlobalDispatcher(client);
}
