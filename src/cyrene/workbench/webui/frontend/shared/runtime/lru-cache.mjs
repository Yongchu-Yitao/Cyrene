export function createLruRecord(maxEntries) {
  var limit = Math.max(1, Number(maxEntries) || 8);
  var order = [];
  var store = Object.create(null);
  function touch(prop) {
    var idx = order.indexOf(prop);
    if (idx >= 0) order.splice(idx, 1);
    order.push(prop);
    while (order.length > limit) {
      var victim = order.shift();
      if (victim !== undefined) delete store[victim];
    }
  }
  return new Proxy(store, {
    get: function (target, prop, receiver) {
      if (typeof prop === "string" && Object.prototype.hasOwnProperty.call(target, prop)) {
        var idx = order.indexOf(prop);
        if (idx >= 0 && idx !== order.length - 1) {
          order.splice(idx, 1);
          order.push(prop);
        }
      }
      return Reflect.get(target, prop, receiver);
    },
    set: function (target, prop, value, receiver) {
      var ok = Reflect.set(target, prop, value, receiver);
      if (ok && typeof prop === "string") touch(prop);
      return ok;
    },
    deleteProperty: function (target, prop) {
      if (typeof prop === "string") {
        var idx = order.indexOf(prop);
        if (idx >= 0) order.splice(idx, 1);
      }
      return Reflect.deleteProperty(target, prop);
    },
  });
}

export function lruMapSet(map, key, value, limit) {
  if (map.has(key)) map.delete(key);
  map.set(key, value);
  while (map.size > limit) {
    var oldestKey = map.keys().next().value;
    if (oldestKey === undefined) break;
    map.delete(oldestKey);
  }
}

export function pruneTimedRecord(record, keepKey, maxEntries, ttlMs, now) {
  var keys = Object.keys(record);
  if (keys.length <= maxEntries) return;
  for (var i = 0; i < keys.length; i += 1) {
    var key = keys[i];
    if (key === keepKey) continue;
    var entry = record[key];
    var expired = !entry || (now - (entry.at || 0) > ttlMs);
    if (expired || Object.keys(record).length > maxEntries) delete record[key];
  }
}
