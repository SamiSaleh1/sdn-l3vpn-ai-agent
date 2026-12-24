// Shows the VPN services of the controller. This page only reads: it changes nothing.
"use strict";

const SERVICES_URL = "restconf/data/ietf-l3vpn-ntw:l3vpn-ntw/vpn-services";
const SECONDS_BETWEEN_READINGS = 10;

// [text on the page, style in style.css]
const STATES = {
  "op-up": ["● Up", "up"],
  "op-down": ["■ Down", "down"],
  "op-unknown": ["? Unknown: a router does not answer", "unknown"],
};

const message = document.getElementById("message");
const refresh = document.getElementById("refresh");
const table = document.getElementById("table");
const rows = document.getElementById("services");
let timer;
let lastReading = "";

// "ietf-vpn-common:op-up" -> "op-up"
function withoutPrefix(name) {
  return name.slice(name.indexOf(":") + 1);
}

// textContent shows a value as text. The browser never runs it as HTML.
function cell(row, text, { tag = "td", lines = 1, style = "" } = {}) {
  const element = document.createElement(tag);
  element.textContent = text;
  element.rowSpan = lines;
  element.className = style;
  row.append(element);
  return element;
}

function describeRouting(access) {
  const protocol = access["routing-protocols"]["routing-protocol"][0];
  if (protocol.bgp) {
    return `BGP, AS ${protocol.bgp["peer-as"]}`;
  }
  const routes = protocol.static?.["cascaded-lan-prefixes"]?.["ipv4-lan-prefixes"] ?? [];
  return `Static: ${routes.map((route) => route.lan).join(", ") || "no route"}`;
}

// One row for each customer link. The name, customer and state cover all rows of the VPN.
function serviceRows(service) {
  const links = service["vpn-nodes"]["vpn-node"].flatMap((node) =>
    node["vpn-network-accesses"]["vpn-network-access"].map((access) => [node["ne-id"], access]),
  );
  return links.map(([router, access], index) => {
    const row = document.createElement("tr");
    if (index === 0) {
      const lines = links.length;
      const status = withoutPrefix(service.status["oper-status"].status);
      const [state, style] = STATES[status] ?? [status, "unknown"];
      row.className = "first";
      cell(row, service["vpn-id"], { tag: "th", lines }).scope = "rowgroup";
      cell(row, service["customer-name"] ?? "", { lines });
      cell(row, state, { lines, style });
    }
    cell(row, `${router} ${access["interface-id"]}`);
    cell(row, access["ip-connection"].ipv4.address[0]["customer-address"]);
    cell(row, describeRouting(access));
    return row;
  });
}

async function readServices() {
  const answer = await fetch(SERVICES_URL, { cache: "no-store" });
  if (!answer.ok) {
    throw new Error(`HTTP ${answer.status}`);
  }
  return (await answer.json())["ietf-l3vpn-ntw:vpn-services"]["vpn-service"];
}

async function update() {
  clearTimeout(timer);
  refresh.disabled = true; // one reading at a time
  try {
    const services = await readServices();
    rows.replaceChildren(...services.flatMap(serviceRows));
    table.hidden = services.length === 0;
    table.classList.remove("old");
    lastReading = new Date().toLocaleTimeString();
    const count = services.length === 1 ? "1 service" : `${services.length} services`;
    message.textContent = `${services.length ? count : "No VPN service"}. Read at ${lastReading}.`;
    message.className = "";
  } catch (error) {
    table.classList.add("old");
    const old = lastReading ? ` The list is from ${lastReading}.` : "";
    message.textContent = `The services could not be read (${error.message}).${old}`;
    message.className = "error";
  } finally {
    refresh.disabled = false;
    timer = setTimeout(update, SECONDS_BETWEEN_READINGS * 1000);
  }
}

refresh.addEventListener("click", update);
update();
