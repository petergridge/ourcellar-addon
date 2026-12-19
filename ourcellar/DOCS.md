# HA Cellar

HA Cellar is a wine-cellar inventory and rack management add-on. Open its web
interface from the Home Assistant sidebar after starting the add-on.

## Configuration

- `allowed_hosts`: Comma-separated hostnames or IP addresses used to reach the
  application. Defaults include localhost and common Home Assistant hostnames.
- `admin_username`: Username for the initial administrator.
- `admin_password`: Strong password used when creating the initial
  administrator. Changing this option does not reset an existing password.

The add-on runs database migrations at startup and keeps its database,
generated secret key, and uploaded files in persistent `/data` storage. Back up
the add-on before upgrading. Existing local add-on data is not automatically
transferred when installing from a repository.

Starter wine styles are added at setup and on upgrade. Existing styles with the
same names are kept unchanged.

In Configure Rack, choose a one- or two-bottle capacity before adding a row or
column. Select an existing cell to change its capacity or enabled state. Pick or
unrack a bottle in position 2 before reducing a cell to one-bottle capacity.

Cellar selection is hidden in the main interface. New racks use the current
default cellar; existing cellars and racks are retained.

Adding bottles from Products reserves them immediately on the current active
pick list. A new list is created when no active list exists, and a list closes
when all of its bottles have been picked or declined.

The sidebar uses Home Assistant ingress. Port 8000 is also available on the
local network; do not expose it directly to the internet.
For local access, include the hostname or IP address used by your browser in
`allowed_hosts`. Nabu Casa ingress is also supported.