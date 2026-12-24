# Premiere Pro Caption Text Style Preset

To ship a 1-click **Noto Sans Ethiopic** track style with EthioCaptions:

1. In Adobe Premiere Pro, select an imported Amharic caption block on a subtitle track.
2. Open **Essential Graphics → Edit**, set the font to **Noto Sans Ethiopic** (recommended: crisp white fill, subtle black stroke/shadow).
3. Under **Track Style**, click **+** → **Create style**, name it `EthioCaptions_NotoSansEthiopic`.
4. Right-click the created style in the **Project Panel** → **Export Text Style…** and save it as:
   `assets/styles/EthioCaptions_NotoSansEthiopic.prtextstyle`

Both `install_windows.bat` and `install_mac.command` automatically copy every `.prtextstyle` file here into Adobe's `Documents/Adobe/Common/Assets/Text Styles/` directory so it appears natively in Premiere's Track Style dropdown.
