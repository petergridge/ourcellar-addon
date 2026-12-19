# HA Cellar Home Assistant add-on

HA Cellar manages wine inventory, rack locations, and pick lists.

## Install

1. In Home Assistant, open **Settings > Add-ons > Add-on Store**.
2. Open the menu, select **Repositories**, and add:
   `https://github.com/petergridge/ourcellar-addon`
3. Find **HA Cellar** in the store and install it.
4. Configure `allowed_hosts`, `admin_username`, and a strong `admin_password`.
5. Start the add-on and open it from the sidebar.

This add-on builds locally on `amd64` and `aarch64`. It stores its database,
secret key, and uploads in Home Assistant's persistent add-on data directory.
Back up existing data before upgrading or moving from a local add-on. A
repository-installed add-on has its own data directory and does not
automatically import data from a local add-on.

For configuration, supported AI providers, and the complete new-user workflow
from rack creation to drinking the wine, see [DOCS.md](ourcellar/DOCS.md#new-user-guide-from-empty-rack-to-empty-bottle).
Release notes shown by Home Assistant are maintained in [CHANGELOG.md](ourcellar/CHANGELOG.md).