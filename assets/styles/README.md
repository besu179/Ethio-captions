# Premiere Pro Caption Text Style Preset

To ship a 1-click Ethiopic track style preset with EthioCaptions:

1. In Adobe Premiere Pro, select an imported Amharic or Tigrinya caption block on a subtitle track.
2. Open **Essential Graphics / Properties → Edit**, set the font to **Noto Sans Ethiopic** (or **Nokia Pure Headline** if testing locally).
3. Under **Track Style**, click **+** → **Create style**, and name it `EthioCaptions_NotoSansEthiopic`.
4. Right-click the style in the **Project Panel** → **Export Text Style…** and save it as:
   `assets/styles/EthioCaptions_NotoSansEthiopic.prtextstyle`

Both `install_windows.bat` and `install_mac.command` automatically copy every `.prtextstyle` file found here into Adobe's `Documents/Adobe/Common/Assets/Text Styles/` directory so it appears natively in Premiere's Track Style dropdown.
