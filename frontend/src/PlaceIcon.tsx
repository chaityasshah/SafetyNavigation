import { Building2, Coffee, Cross, Fuel, GraduationCap, Hospital, Landmark, MapPin, Route, Shield, ShoppingBag, TrainFront } from 'lucide-react'

export type IconKey = 'shop' | 'food' | 'hospital' | 'pharmacy' | 'police' | 'fuel'
  | 'transit' | 'residential' | 'street' | 'landmark' | 'education' | 'pin'

export function iconKey(category: string): IconKey {
  if (['shop', 'supermarket', 'convenience', 'commercial_complex'].includes(category)) return 'shop'
  if (['food_drink', 'food_drink_market', 'restaurant', 'cafe'].includes(category)) return 'food'
  if (category === 'clinic' || category === 'hospital') return 'hospital'
  if (category === 'pharmacy' || category === 'police' || category === 'fuel' || category === 'transit' || category === 'street') return category
  if (['building', 'residential', 'named_property', 'neighbourhood'].includes(category)) return 'residential'
  if (category === 'school' || category === 'college') return 'education'
  if (['landmark', 'junction', 'entrance', 'public_facility'].includes(category)) return 'landmark'
  return 'pin'
}

const icons = {
  shop: ShoppingBag, food: Coffee, hospital: Hospital, pharmacy: Cross, police: Shield,
  fuel: Fuel, transit: TrainFront, residential: Building2, street: Route, landmark: Landmark, education: GraduationCap, pin: MapPin,
}

export function PlaceIcon({ category }: { category: string }) {
  const Icon = icons[iconKey(category)]
  return <Icon size={16} aria-hidden="true" />
}
