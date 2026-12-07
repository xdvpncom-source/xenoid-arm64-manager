# Controller graphics compatibility addon

Supports the original v1 and typed public v2 cold-boot lineage readers.
The global controller SDK and Android device state are unchanged.
For a previous addon, reverse its SDK layer and then its maintenance
layer with the original owner archives before applying this bundle.
Keep all original archives. The new maintenance archive is namespaced
by both controller source and tail hash.

python3 install-controller-addon.py --check
python3 install-controller-addon.py --apply --restart-controller
