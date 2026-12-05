// Only when mirror configured (default OFF): runs the TCP Sender mirror
// only when STEP 3 set 'mirror.send' - true only for result messages with
// CFG.MIRROR_HOST / MIRROR_PORT set in STEP 1.
String(channelMap.get('mirror.send')) === 'true'
