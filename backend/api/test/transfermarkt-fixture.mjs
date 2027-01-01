// The disputed key can belong to a newer identity than the one the ledger records.
export function quarantinePlayerLink(owner, player, key) {
  return owner.query(
    `INSERT INTO ops.reep_links(entity_type, target_provider, target_key, entity_id, reep_id, release_stamp,
       release_sha256, direction, anchor_tier, anchor_provider, anchor_key, status)
     VALUES ('player','transfermarkt',$1,$2,'r1','v1',repeat('a',64),'forward','tier0a','pitchapi',
             api.public_id('player',$2),'quarantined')`,
    [key, player],
  );
}
