
async function searchGeoapify(searchText) {
  try {
    const params = new URLSearchParams({
      text: searchText
    });

    const response = await fetch(
      MAP_API_URL + '/api/geocode?' + params.toString()
    );

    if (!response.ok) {
      return [];
    }

    const data = await response.json();

    return (data.results || []).map(function(item) {
      const directHouse = String(
        item.housenumber || ''
      ).trim();

      const lineMatch = String(
        item.address_line1 || ''
      ).match(/\d+[а-яa-z]?(?:[-/]\d+[а-яa-z]?)?/i);

      const formattedMatch = String(
        item.formatted || ''
      ).match(/\d+[а-яa-z]?(?:[-/]\d+[а-яa-z]?)?/i);

      const houseNumber =
        directHouse ||
        (lineMatch ? lineMatch[0] : '') ||
        (formattedMatch ? formattedMatch[0] : '');

      return {
        lat: Number(item.lat),
        lon: Number(item.lon),
        label: item.formatted || searchText,
        name: item.name || '',
        street: item.street || '',
        housenumber: houseNumber.toLowerCase(),
        city: item.city || '',
        state: item.state || '',
        county: item.county || '',
        suburb: item.suburb || '',
        resultType: item.result_type || '',
        objectClass: item.category || '',
        addressType: item.address_type || '',
        source: 'geoapify'
      };
    }).filter(function(item) {
      return validCoordinates(item.lat, item.lon);
    });

  } catch (error) {
    console.warn('Geoapify search error:', error);
    return [];
  }
}

