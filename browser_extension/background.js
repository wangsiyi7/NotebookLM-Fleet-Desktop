importScripts("discovery.js");

async function start(reason) {
  await chrome.storage.local.remove(["token", "baseUrl", "cachedAccounts"]);
  await chrome.alarms.clear("fleet_cookie_keepalive");
  await chrome.alarms.clear("fleet_cookie_rotation_debounce");
  await FleetDiscovery.ensureAlarm();
  await chrome.alarms.clear("fleet_usage_request");
  await FleetDiscovery.sync(reason);
}
chrome.runtime.onInstalled.addListener(() => start("install"));
chrome.runtime.onStartup.addListener(() => start("startup"));
chrome.alarms.onAlarm.addListener(async alarm => {
  if (alarm.name === FleetDiscovery.ALARM) await FleetDiscovery.sync("alarm");
});
