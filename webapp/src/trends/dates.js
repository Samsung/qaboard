// The days written along the commits, for the trends' charts and for the app's chart of a metric (src/commitLists/evolutionAxis.js).

const year_of = date => new Date(date).getFullYear();

// "Dec 8", or "Dec 8, 2021" with its year. '' without a date.
const short_date = (date, { year = false } = {}) => {
  const d = new Date(date ?? NaN);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('en', { month: 'short', day: 'numeric', ...(year ? { year: 'numeric' } : {}) });
};

// A commit's day where it stands alone, like in a tooltip: "Dec 8, 2021"
export const full_date = date => short_date(date, { year: true });

// The labels under commits, oldest first, [{ id, date }]: a commit's day, or its short hash when the label before it says the same
// day (commits on the same day would read "Dec 8, Dec 8, Dec 8"). Over several years, the first label and those where the
// year changes say it: "Aug 2, 2021, Oct 4, Sep 21, 2022" (else September seems to come after October).
export function dayLabels(commits) {
  const years = commits.map(({ date }) => year_of(date));
  const several_years = new Set(years.filter(year => !Number.isNaN(year))).size > 1;
  let previous_day = null, said_year = null;
  return commits.map(({ id, date }, i) => {
    const day = full_date(date);
    const same_day = day === previous_day;
    previous_day = day;
    if (!day || same_day) return (id ?? '').slice(0, 7);
    if (!several_years || years[i] === said_year) return short_date(date);
    said_year = years[i];
    return day;
  });
}
