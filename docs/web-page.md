# The web page

The controller serves a page at `http://127.0.0.1:8000/`. It lists the VPN services: name,
customer, state, routers, interfaces, customer addresses and routing. It only reads: it cannot
create or delete a VPN.

| File in `controller/web/` | Content |
|---|---|
| `index.html` | The structure of the page |
| `page.js` | The program: it reads the list from the API and fills the table |
| `style.css` | The colours and spacing, for a light or a dark screen |
| `icon.svg` | The small image in the browser tab |

## States

| On the page | Status in the API | Meaning |
|---|---|---|
| Up | `op-up` | On each router the VPN is up, and each BGP session is established |
| Down | `op-down` | A router answers that a part of the VPN does not work |
| Unknown | `op-unknown` | A router does not answer |

With static routes there is no BGP session, so the state shows only that the VPN is up on the
routers.

## Choices

- **No library and no build step.** The browser runs the files as they are.
- **The state is read from the routers at each reading**, 10 seconds after the previous one
  has finished. A router that does not answer can delay a reading by 30 seconds or more.
- **If a reading fails**, the page keeps the last list, makes it paler and gives its time.
- **Values are shown as text, never as HTML.** A customer name that contains code is displayed,
  not run. The page also tells the browser to load files from the controller only.

## Open it from another computer

Port 8000 is open only on the machine of the lab, because the API has no login. SSH can carry
the connection. On the other computer:

    ssh -L 8000:127.0.0.1:8000 -i KEY rocky@PUBLIC-IP

While this connection is open, `http://127.0.0.1:8000/` on that computer shows the page.
