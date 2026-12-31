// @ts-check
// Lists grouped by a property
/** @type {<T>(array: T[], prop: keyof T) => Record<string, T[]>} */
export const groupBy = (array, prop) => {
  return array.reduce(function (groups, item) {
    /** @type {any} its text is the group's key */
    var val = item[prop];
    groups[val] = groups[val] || [];
    groups[val].push(item);
    return groups;
  }, /** @type {Record<string, typeof array>} */ ({}));
};

/** @type {<T>(array: T[], prop: keyof T) => Record<string, T[]>} */
export const groupByObject = (array, prop) => {
  return array.reduce(function (groups, item) {
    var val = JSON.stringify(item[prop]);
    groups[val] = groups[val] || [];
    groups[val].push(item);
    return groups;
  }, /** @type {Record<string, typeof array>} */ ({}));
};
