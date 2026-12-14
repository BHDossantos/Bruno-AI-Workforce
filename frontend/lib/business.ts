// The business phone number shown on the public pages (opt-in form, Terms).
// Set NEXT_PUBLIC_BUSINESS_PHONE on the frontend service to change it (Next bakes
// NEXT_PUBLIC_* in at build time, so redeploy the frontend after changing it).
// The backend's own copy is the Business phone number in Setup (BUSINESS_PHONE);
// change both together.
export const BUSINESS_PHONE = process.env.NEXT_PUBLIC_BUSINESS_PHONE || "857-380-1011";
