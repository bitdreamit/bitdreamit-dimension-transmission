// Only for result messages: the lis_cache DB Writer runs for RESULTS /
// QC_RESULTS. QUERY messages are answered by the registry push (STEP 2),
// DOWNLOAD_ACK / PLUGIN_SELF_ACK / NOISE write nothing.
var _m = String(channelMap.get('mode') == null ? '' : channelMap.get('mode'));
return _m === 'RESULTS' || _m === 'QC_RESULTS';
