[out:json][timeout:40][bbox:21.1395,72.7660,21.1583,72.7859];
way[highway]->.roads;
(
  .roads;
  node(w.roads);
  nwr[shop];
  nwr[amenity~"^(cafe|restaurant|fast_food|food_court|bar|pub|ice_cream|marketplace|pharmacy|hospital|clinic|police|bus_station)$"];
  nwr[healthcare];
  nwr[public_transport~"^(stop_position|platform|station)$"];
  nwr[highway~"^(bus_stop|street_lamp|crossing)$"];
  nwr[railway~"^(station|halt|tram_stop|subway_entrance)$"];
  nwr[entrance];
  nwr[man_made=surveillance];
  nwr[name~"platina",i];
);
out meta geom;
out count;
