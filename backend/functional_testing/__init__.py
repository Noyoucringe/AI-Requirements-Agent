"""Functional testing of this application by driving it the way people do.

A run starts a throwaway copy of the application (own database, mocked inference, synthetic
identities, loopback only), drives a scripted multi-user scenario in real browsers, checks the
outcome a second time in the database, keeps the evidence, and removes the copy. Nothing here
touches the product database except reading who asked and writing one audit event.
"""
