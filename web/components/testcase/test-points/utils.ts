/**
 * test-points/utils.ts — shared constants for the test-point workbench.
 *
 * GENERATABLE marks the review statuses whose points may feed case
 * generation; used by the main page to compute the "generatable" selection.
 */
export const GENERATABLE = new Set(["approved", "edited", "added_manual", "auto_approved"]);
