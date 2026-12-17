# Fronts, battles and supply
source: save | as of 1938-06-01 | file: you/fronts.md

## Fronts
count: 0
history_from: 1938-01-01
saves_read: 2
note: movement is the provinces of the enemy's land you hold and of yours it holds, compared between the saves read; battles over the period are the ones seen in those saves (their winner is who held the province afterwards); in contact means your divisions on or next to a province where an enemy division stands; reading (stuck or losing) is computed from these numbers, with the tools that address it

## Battles (look view=battles lists every division in each)
count: 1
yours: 0
shown: 1
note: who_is_winning is an estimate (battles.py): hours to break = organisation on the line / organisation lost per hour, attacker_share = T_att/(T_att+T_def); falls back to the loss rates, then the damage race. Enemy divisions show organisation and strength as a share of their template's best copy.
battles:
  - kind land; state Sungkiang; terrain plains; duration_days 7.8; yours no
    attacker:
      countries: MAN
      divisions: 2
    defender:
      countries: JAP
      divisions: 1
    who_is_winning: attacker_share 0.56; verdict attacker ahead; basis organisation lost per hour (last 24 h); estimate yes

## Attack odds (best approach per enemy-held state; look view=odds for every approach)
note: power of a division = template combat width / 20 x organisation share x strength share (shares of the best copy of its template); the defender's also x (1 + entrenchment x DIG_IN_FACTOR). Only the strongest divisions that fit the battle's combat width count. The defender is exact when it fights your divisions or your army intel on its country is 70%+, an estimate range below that, and only its count (fresh standard divisions assumed) under 5%. effective ratio = own power x the ground multiplier / defender power; 1.15 or better is worth attacking. Not counted: equipment, technology, experience. An approach with no defender is one empty province as of the save, not an empty state.

## Pockets
note: cut off = no path over land or a strait, held by the same side, to that side's capital state or a naval base. Not yet starving: divisions carry a few days of supply; out of supply they fight at the encircled penalty (-30% in vanilla).

## Border states on the other side (holder: state [terrain])
- AFG: Herat [urban], Qataghan [mountain], Maymanah [desert]
- D04(LAT rebels): Latgale [forest]
- D05(EST rebels): Tartu [forest], Virumaa [forest]
- FIN: Karjala [forest], Salla [forest], Lappi [forest], Kuopio [forest], Petsamo [marsh], Oulu [forest]
- JAP: South Sakhalin [hills]
- MAN: Heilungkiang [plains], Sungkiang [plains], Hulunbuir [hills], Hamgyong [forest]
- MON: Ulaanbaatar [forest], Khovd [mountain], Dornod [forest], Khövsgöl [forest]
- PER: Tehran [mountain], Khorasan [mountain], West Azerbaijan [mountain], Gilan [hills], East Azerbaijan [hills], North Khorasan [mountain]
- POL: Lwów [forest], Wołyn [marsh], Polesie [marsh], Nowogródek [forest], Wilejka [forest]
- ROM: Bessarabia [plains], Southern Bessarabia [plains]
- SIK: Urumqi [mountain], Dzungaria [hills], Yarkand [mountain]
- TAN: Tannu Tuva [mountain]
- TUR: Trabzon [plains], Van [hills]

## Supply
system: trucks 101; trucks_wanted 180; buffer 1.5; railways_lost_recent 0; trains_lost_recent 0; trucks_lost_attrition_recent 0; trucks_lost_killed_recent 0
hubs:
  - province 121; state Yaroslavl; hub_level 1
  - province 306; state Smolensk; hub_level 1
  - province 418; state Kharkov; hub_level 1
  - province 476; state Vinnytsia; hub_level 1
  - province 525; state Kiev; hub_level 1
  - province 719; state Krasnodar; hub_level 1
  - province 957; state Vladivostok; hub_level 1
  - province 1278; state Ufa; hub_level 1
  - province 1292; state Chelyabinsk; hub_level 1
  - province 1459; state Tashkent; hub_level 1
  - province 1554; state Navoi; hub_level 1
  - province 1599; state Georgia; hub_level 1
  - province 1821; state Sverdlovsk; hub_level 1
  - province 3134; state Murmansk; hub_level 1
  - province 3140; state Tikhvin; hub_level 1
provinces_with_railway: 545
average_railway_level: 1.76
divisions:
  count: 115
  average_supply_percent: 126
  below_70_percent:
    - id 412; state Vladivostok; province 664; supply 11
    - id 470; state Onega; province 11181; supply 14
    - id 502; state Onega; province 9074; supply 14
    - id 395; state Onega; province 6175; supply 14
    - id 504; state Onega; province 80; supply 14
    - id 495; state Onega; province 2998; supply 14
    - id 388; state Vladivostok; province 6684; supply 25
    - id 446; state Vladivostok; province 3787; supply 25
    - id 423; state Vladivostok; province 3815; supply 25
    - id 453; state Murmansk; province 74; supply 26
    - id 396; state Murmansk; province 9123; supply 26
    - id 464; state Murmansk; province 98; supply 27
    - id 392; state Vladivostok; province 6686; supply 27
    - id 434; state Luga; province 104; supply 34
    - id 490; state Luga; province 104; supply 34
