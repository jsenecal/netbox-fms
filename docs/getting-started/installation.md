# Installation

## Prerequisites

- NetBox 4.7 or later, fully installed and operational
- Python 3.12 or later

## Install the Plugin

Install `netbox-fms` using pip within the same Python environment that NetBox uses:

```bash
pip install netbox-fms
```

## Enable the Plugin

Add `netbox_fms` to the `PLUGINS` list in your NetBox `configuration.py`:

```python
PLUGINS = [
    'netbox_fms',
]
```

## Run Database Migrations

Apply the plugin's database migrations:

```bash
cd /opt/netbox/netbox
python manage.py migrate
```

## Collect Static Files

Copy the plugin's static files into NetBox's `STATIC_ROOT`:

```bash
cd /opt/netbox/netbox
python manage.py collectstatic --no-input
```

The splice editor, the fiber trace view and the FMS stylesheets are served as static files. If this step is skipped, those pages load without their scripts and styling and the splice editor does not render.

## Restart NetBox Services

Restart both the NetBox WSGI service and the background worker. The exact command depends on your process manager:

```bash
# If using systemd
sudo systemctl restart netbox netbox-rq

# If using supervisord
sudo supervisorctl restart netbox netbox-rq
```

## Verify the Installation

Log in to NetBox and confirm that the **FMS** menu appears in the sidebar navigation. If the menu is not visible, check that:

1. The plugin is listed in `PLUGINS` within `configuration.py`.
2. Migrations have been applied without errors.
3. The NetBox services have been fully restarted.

The splice editor is the quickest check that the static files were collected, but it needs data first: a device only shows its **Splice Editor** tab once it has a splice plan or fiber cables, and a splice plan has a **Visual Editor** tab. If either editor does not render, or FMS pages appear unstyled, the static files have not been collected: run `collectstatic` again and reload the page. The browser's developer console shows the same problem as 404 responses for files under `static/netbox_fms/`.

## Upgrading

After upgrading the plugin (`pip install --upgrade netbox-fms`), repeat the migration, static file and restart steps. A release may ship new builds of the scripts and stylesheets, so skipping `collectstatic` can leave the browser running the previous version's assets:

```bash
cd /opt/netbox/netbox
python manage.py migrate
python manage.py collectstatic --no-input
sudo systemctl restart netbox netbox-rq
```

NetBox's own `upgrade.sh` runs both `migrate` and `collectstatic`, so the plugin is covered during a NetBox upgrade as long as `netbox-fms` is listed in `local_requirements.txt`.
