"""Getting firmware onto a board and a debug path open to it.

- :mod:`aiedbg.deploy.unified` — the ``aiedbg-deploy`` command.
- :mod:`aiedbg.deploy.board_setup` — the ``aiedbg-setup`` command (proxy +
  debug server + network checks).
- :mod:`aiedbg.deploy.lab_cli`, :mod:`aiedbg.deploy.customer_lab`,
  :mod:`aiedbg.deploy.attach` — farm/systest orchestration over SSH and XSDB.
- :mod:`aiedbg.deploy.farm_staging` — SCP artifacts to a farm host.
- :mod:`aiedbg.deploy.binary_client` — standalone check of the board's binary
  protocol.
- ``aiedbg/deploy/proxy/`` — the C TCP forwarder built on the farm host.

These modules used to live in top-level ``scripts/``, ``clients/``, and
``proxy/`` directories that were force-installed beside ``site-packages/``, and
they loaded each other with ``importlib.util.spec_from_file_location`` against a
guessed repo root. Now they are ordinary modules importing each other normally.
"""
