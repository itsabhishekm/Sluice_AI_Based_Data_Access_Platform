/** Display label for a database, table or column name: "biosafety_oversight" becomes "Biosafety oversight". Display only; the real name is
 *  still what goes to the API. */
export const pretty = (name: string) => {
  const s = name.replace(/_/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
};

/** The first name for the header: "Dr. Elena Marquez" becomes "Elena". A title in front is skipped; nothing usable gives null. */
export const firstName = (full: string | null | undefined) => {
  const words = (full ?? "").trim().split(/\s+/).filter(Boolean);
  const i = words.findIndex((w) => !/^(dr|prof|professor|mr|mrs|ms|mx)\.?$/i.test(w));
  return i < 0 ? null : words[i];
};
