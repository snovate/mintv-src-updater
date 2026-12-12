package com.fongmi.android.tv.model.broadcast;

/** Pure explicitly lists Kick in retiredSiteIds; no invented network endpoints. */
final class KickProvider extends DirectRoomProvider {
    public String id() { return "kick"; }
    public String name() { return "Kick"; }
    @Override public Availability availability() { return Availability.RETIRED; }
    @Override public String limitation() { return "RETIRED_IN_PURE_REFERENCE"; }
    @Override public Page rooms(String category, int page) throws Exception {
        throw new java.io.IOException(limitation());
    }
    @Override public Play play(String room) throws Exception {
        throw new java.io.IOException(limitation());
    }
}
