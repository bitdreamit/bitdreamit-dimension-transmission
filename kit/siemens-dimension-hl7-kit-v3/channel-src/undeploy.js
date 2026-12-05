// This script executes once when the channel is undeployed.
// You only have access to the globalMap and globalChannelMap here to
// persist data. The DimensionOrderRegistry lives in the JVM and SURVIVES
// an undeploy (it is keyed in the global map scope of the plugin) - if you
// want a clean bench after undeploying, clear the queue explicitly from a
// scratch channel or restart Mirth.
return;