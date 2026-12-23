# BankList

A RuneScape 3 plugin that reads your bank and gives you a list to paste into the Bank sorter page.
It asks for no permissions, only reads, and sends nothing anywhere.

## Try it (no approval needed, beta worlds only)

1. Open the beta client: paste `jagex:launch=runescape,args=%5BconfigURI=rs-launch://www.runescape.com/jav_config_beta.ws%5D` into your browser's address bar.
2. Put the `bank-list` folder in `dev_plugins` inside the beta client's folder. Create `dev_plugins` if it is missing.
   - Windows: `C:\ProgramData\Jagex\RuneScape-BETA\dev_plugins\bank-list`
   - Mac: `/Users/<you>/Jagex/RuneScape-BETA/dev_plugins/bank-list`
3. In the beta lobby, press "import save" to bring in your live character, then log in.
4. Open the console with Alt and the key under Esc. Enter `prf`, then `pon BankList`.
5. Open your bank. A window lists its items.
6. Click the box near the bottom of the window, press Ctrl+A, then Ctrl+C, and paste into the Bank sorter.
   If there is more than one list, press "Next list" and paste each one on a new line.

To go back to the live game, close the game and the launcher, then start them as usual.

After changing the code, enter `prl BankList` in the console. Tests: `pytest tests/test_plugin.py` (needs Lua 5.4).
